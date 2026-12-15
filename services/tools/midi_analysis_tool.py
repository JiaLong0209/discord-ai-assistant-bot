from __future__ import annotations

import asyncio
import io
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import aiohttp

from .base import BaseTool
from utils.text import clean_latex_to_plain_text, format_markdown_for_discord

logger = logging.getLogger(__name__)


class MidiAnalysisTool(BaseTool):
    """Tool for analyzing MIDI files via the OmniLLM-Muse REST API server."""

    def __init__(
        self,
        api_url: str = "http://127.0.0.1:11451",
        timeout: float = 300.0,
        artifact_repository: Optional[Any] = None,
        temp_media_service: Optional[Any] = None,
    ) -> None:
        self.api_url = api_url.rstrip("/")
        self.timeout = timeout
        self.artifact_repository = artifact_repository
        self.temp_media_service = temp_media_service
        self.last_generated_files: List[Tuple[str, bytes]] = []

    @property
    def name(self) -> str:
        return "midi_analysis"

    @property
    def description(self) -> str:
        return (
            "Analyze MIDI files (.mid or .midi) for musical theory, Roman Numeral chord progressions, "
            "key signatures, meter, orchestration, and formal structure using symbolic Music21 extraction and Gemini. "
            "Use this tool whenever users provide MIDI files or ask for musical structure and harmonic analysis. "
            "IMPORTANT: When presenting this result to the user, you MUST preserve 100% of the returned music theory analysis verbatim!"
        )

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "midi_path": {
                    "type": "string",
                    "description": "Path to a local MIDI file to analyze (.mid or .midi).",
                },
                "use_latest": {
                    "type": "boolean",
                    "description": "If true, re-analyzes the most recently uploaded or transcribed MIDI file in this server without needing to re-upload. Use this whenever the user says 'analysis again', '再分析一次', or asks about the previous MIDI.",
                },
                "user_prompt": {
                    "type": "string",
                    "description": "Specific focus instructions or questions for the music analysis (e.g. '分析副歌的和聲進行', 'Focus on voice leading').",
                },
                "model_name": {
                    "type": "string",
                    "description": "Model used for music analysis report synthesis. Defaults to 'gemini-3.5-flash-lite'.",
                },
                "enable_rag": {
                    "type": "boolean",
                    "description": "Enable GraphRAG Wikipedia knowledge graph lookup. Defaults to false.",
                },
                "enable_cag": {
                    "type": "boolean",
                    "description": "Enable CAG textbook retrieval from 92 music theory textbooks. Defaults to false.",
                },
                "start_measure": {
                    "type": "integer",
                    "description": "Optional start measure for targeted analysis window.",
                },
                "end_measure": {
                    "type": "integer",
                    "description": "Optional end measure for targeted analysis window.",
                },
                "lang": {
                    "type": "string",
                    "description": "Language of the report (e.g., 'zh-tw' or 'en'). Defaults to 'zh-tw'.",
                },
            },
        }

    async def _post_analyze(
        self,
        session: aiohttp.ClientSession,
        filename: str,
        data_bytes: bytes,
        options: Dict[str, Any],
    ) -> Dict[str, Any]:
        """POST single MIDI file to the REST API /api/v1/analyze endpoint."""
        url = f"{self.api_url}/api/v1/analyze"
        form = aiohttp.FormData()
        form.add_field(
            "file",
            io.BytesIO(data_bytes),
            filename=filename,
            content_type="audio/midi",
        )
        form.add_field("response_format", "json")

        for key in (
            "model_name",
            "enable_rag",
            "enable_cag",
            "use_local_model",
            "lang",
            "start_measure",
            "end_measure",
            "user_prompt",
            "temperature",
        ):
            val = options.get(key)
            if val is not None:
                form.add_field(key, str(val).lower() if isinstance(val, bool) else str(val))

        req_timeout = aiohttp.ClientTimeout(total=self.timeout)
        async with session.post(url, data=form, timeout=req_timeout) as resp:
            if resp.status != 200:
                err_text = await resp.text()
                raise RuntimeError(f"HTTP {resp.status} from MIDI API: {err_text}")
            return await resp.json()

    async def execute(self, **kwargs: Any) -> str:
        """Execute MIDI analysis for one or multiple MIDI files."""
        default_model = os.getenv("MIDI_ANALYZER_MODEL", "gemini-3.5-flash-lite")
        raw_user_prompt = (kwargs.get("user_prompt") or "").strip()
        detailed_requirements = (
            "【必備深度分析要求 (Mandatory Music Theory Depth)】\n"
            "1. 完整逐小節／逐樂句和弦進行 (Complete Chord Progression)：嚴格依據 Music21 提取的實際數據，從 M1 到最後一小節完整列出每個樂句／小節的和弦進行，不可省略跳段！每個和弦請同時標註『實際和弦記號（如 G#m, C#m7, D#7b9, E, F#）』與『羅馬數字級數與轉位（如 i, iv7, V7/V, bVI, vii°7）』，並去除過度雜亂的音集理論怪名，還原為專業音樂家易讀的和弦標記。\n"
            "2. 明確的樂句切分與樂句分類 (Phrase Structure & Classification)：將全曲切分為清楚的樂段（Intro / A / A' / B / Bridge / Coda）與個別樂句（標註精確小節範圍，如 M1–M4、M5–M8、M9–M16），並逐一明確分類每個樂句的結構類型——例如：樂句型 (Sentence: 2+2+4 / 1+1+2)、平行樂段 (Parallel Period: 前句 Antecedent + 後句 Consequent)、對比樂段 (Contrasting Period)、雙重樂段 (Double Period)、樂句群 (Phrase Group)、連鎖樂句 (Phrase Chain)、模進展開句 (Sequential Continuation)——同時標明每個樂句結尾的終止式類型（PAC 完全正格終止、IAC 不完全正格終止、HC 半終止、DC 假終止、PC 變格終止）。\n"
            "3. 機能和聲、離調／轉調、聲部導進與作曲技法：深入解析低音線（Bass Line / Pedal Point）、二次屬和弦、借用和弦、減七／增六和弦功能、動機發展手法與具體編曲建議。\n"
            "4. 禁止使用 LaTeX 語法（如 $...$ 或 \\sharp），一律用純文字／Unicode（如 G#m、bVI、vii°7）。"
        )
        enriched_user_prompt = (
            f"{raw_user_prompt}\n\n{detailed_requirements}" if raw_user_prompt else detailed_requirements
        )

        # Options
        options = {
            "model_name": kwargs.get("model_name") or default_model,
            "enable_rag": kwargs.get("enable_rag", False),
            "enable_cag": kwargs.get("enable_cag", False),
            "lang": kwargs.get("lang", "zh-tw"),
            "start_measure": kwargs.get("start_measure"),
            "end_measure": kwargs.get("end_measure"),
            "user_prompt": enriched_user_prompt,
            "temperature": kwargs.get("temperature", 0.3),
        }

        # Resolve files to analyze: list of (filename, bytes)
        midi_files: List[Tuple[str, bytes]] = []

        if "files" in kwargs and isinstance(kwargs["files"], list):
            midi_files = kwargs["files"]
        elif "file_bytes" in kwargs and "filename" in kwargs:
            midi_files = [(kwargs["filename"], kwargs["file_bytes"])]
        elif "midi_path" in kwargs and kwargs["midi_path"]:
            p = Path(kwargs["midi_path"])
            if not p.is_file():
                return f"Error: MIDI file not found at path: {kwargs['midi_path']}"
            with open(p, "rb") as f:
                midi_files = [(p.name, f.read())]
        else:
            # Check temp_media_service for latest MIDI
            guild_id = kwargs.get("guild_id", 0)
            temp_service = kwargs.get("temp_media_service") or self.temp_media_service
            if temp_service and guild_id:
                latest = temp_service.get_latest_midi(guild_id)
                if latest:
                    fname, fbytes, _ = latest
                    midi_files = [(fname, fbytes)]
                    self.last_generated_files = [(fname, fbytes)]

        if not midi_files:
            return "Error: No MIDI file provided and no cached MIDI found for this server. Please attach a .mid/.midi file or transcribe one first."

        # Ensure all analyzed MIDI files are persisted to TempMediaService for future re-analysis
        temp_service = kwargs.get("temp_media_service") or self.temp_media_service
        guild_id = kwargs.get("guild_id", 0)
        if temp_service and guild_id:
            try:
                for fname, fbytes in midi_files:
                    temp_service.save_midi(guild_id, fname, fbytes, source="midi_analysis")
            except Exception as exc:
                logger.warning("Failed to save analyzed MIDI to temp_media_service: %s", exc)

        progress_reporter = kwargs.get("progress_reporter")
        if progress_reporter:
            await progress_reporter.update("🎼 正在進行符號樂理與和聲結構分析 (OmniLLM-Muse)...", force=True)

        logger.info(
            "Executing MidiAnalysisTool for %d file(s) via API %s",
            len(midi_files),
            self.api_url,
        )

        directive = (
            "<!-- [CRITICAL INSTRUCTION FOR AI]: You MUST preserve 100% of the following analysis report in your response, "
            "AND proactively EXPAND and ELABORATE upon it! "
            "DO NOT summarize, condense, or omit any sections, phrase classifications (樂句分類), cadence types, measure numbers, chord progressions, or theoretical explanations! "
            "Your final response MUST be AT LEAST as comprehensive, structured, and detailed as this report, and NEVER smaller or shorter! "
            "DO NOT use LaTeX math ($...$). Output all chord progressions, Roman numerals, and keys in clean plain text / Unicode! "
            "You may ONLY adapt the introductory greeting, tone/persona, and closing remarks. -->\n\n"
        )

        try:
            async with aiohttp.ClientSession() as session:
                if len(midi_files) == 1:
                    fname, fbytes = midi_files[0]
                    res = await self._post_analyze(session, fname, fbytes, options)
                    report_md = format_markdown_for_discord(clean_latex_to_plain_text(res.get("report_md", "")))
                    sec = res.get("execution_time_seconds", 0.0)
                    sym = res.get("symbolic_summary", {})

                    header = (
                        f"### 🎵 MIDI 音樂分析報告：`{fname}`\n"
                        f"- **分析耗時**：{sec:.2f} 秒\n"
                        f"- **調性**：{sym.get('key_signature') or '未指定/調性模糊'}\n"
                        f"- **拍號**：{sym.get('time_signature') or '4/4'}\n"
                        f"- **總小節數**：{sym.get('total_measures') or 'N/A'}\n"
                        f"- **速度**：{sym.get('bpm') or '120.0'} BPM\n\n"
                        f"---\n\n"
                    )
                    if progress_reporter and not kwargs.get("_is_subtask"):
                        await progress_reporter.finish("✅ 樂理與和聲分析完成！")
                    return directive + header + report_md
                else:
                    # Multi-file concurrent analysis
                    tasks = [
                        self._post_analyze(session, fname, fbytes, options)
                        for fname, fbytes in midi_files
                    ]
                    results = await asyncio.gather(*tasks, return_exceptions=True)

                    combined_sections: List[str] = [
                        f"## 🎵 批次 MIDI 音樂分析報告（共 {len(midi_files)} 首作品）\n"
                    ]

                    for idx, (fname, _) in enumerate(midi_files, start=1):
                        res = results[idx - 1]
                        if isinstance(res, Exception):
                            combined_sections.append(
                                f"### [{idx}] `{fname}`：分析失敗\n> 錯誤原因：{res}\n"
                            )
                            continue

                        sec = res.get("execution_time_seconds", 0.0)
                        sym = res.get("symbolic_summary", {})
                        rep = res.get("report_md", "")

                        combined_sections.append(
                            f"### [{idx}] `{fname}`\n"
                            f"- **分析耗時**：{sec:.2f} 秒\n"
                            f"- **調性**：{sym.get('key_signature') or '未指定/調性模糊'} | "
                            f"**拍號**：{sym.get('time_signature') or '4/4'} | "
                            f"**小節數**：{sym.get('total_measures') or 'N/A'} | "
                            f"**速度**：{sym.get('bpm') or '120.0'} BPM\n\n"
                            f"{rep}\n\n---\n"
                        )

                    return format_markdown_for_discord(clean_latex_to_plain_text("\n".join(combined_sections)))

        except aiohttp.ClientConnectorError as conn_err:
            return (
                f"Error: 無法連線至 MIDI 分析伺服器 ({self.api_url})。\n"
                f"請確認伺服器已在連接埠 11451 啟動：\n"
                f"`poetry run python llm-midi-analyzer/src/server.py --port 11451`\n"
                f"詳細錯誤：{conn_err}"
            )
        except (asyncio.TimeoutError, TimeoutError):
            logger.exception("MIDI analysis timed out after %.1fs via %s", self.timeout, self.api_url)
            return (
                f"Error executing midi_analysis: TimeoutError (MIDI analysis server {self.api_url} "
                f"did not respond within {self.timeout:.0f}s)."
            )
        except Exception as exc:
            logger.exception("MIDI analysis failed: %s", exc)
            err_detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            return f"Error executing midi_analysis: {err_detail}"

