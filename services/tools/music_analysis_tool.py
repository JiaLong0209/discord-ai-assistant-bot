from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from .base import BaseTool
from .midi_analysis_tool import MidiAnalysisTool
from .music_to_midi_tool import MusicToMidiTool
from .progress_reporter import DiscordProgressReporter
from utils.text import clean_latex_to_plain_text, format_markdown_for_discord

logger = logging.getLogger(__name__)


class MusicAnalysisTool(BaseTool):
    """End-to-end full music pipeline: Converts audio (MP3/WAV) or YouTube to MIDI, then analyzes harmony with OmniLLM-Muse."""

    def __init__(
        self,
        music_to_midi_tool: MusicToMidiTool,
        midi_analysis_tool: MidiAnalysisTool,
        artifact_repository: Optional[Any] = None,
        ai_provider: Optional[Any] = None,
    ) -> None:
        self.music_to_midi_tool = music_to_midi_tool
        self.midi_analysis_tool = midi_analysis_tool
        self.artifact_repository = artifact_repository
        self.ai_provider = ai_provider
        self.last_generated_files: List[Tuple[str, bytes]] = []

    @property
    def name(self) -> str:
        return "music_analysis"

    @property
    def description(self) -> str:
        return (
            "Music theory, chord progression, and AI audio-to-MIDI transcription engine. "
            "Use this tool ONLY for pure music, songs, tracks, BGM, or instrumental audio where the user wants to analyze the musical composition itself (Roman Numeral chord analysis, key tonality, and MIDI transcription). "
            "IMPORTANT: Do NOT use this tool for commentary, tutorials, reviews, vlogs, or educational videos that happen to talk about music theory — use 'video_analysis' for those videos instead. Do not invoke concurrently with 'video_analysis'."
        )

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "YouTube video or track URL to transcribe and analyze.",
                },
                "file_path": {
                    "type": "string",
                    "description": "Optional local path to an audio file (.mp3, .wav, .flac, etc.).",
                },
                "user_prompt": {
                    "type": "string",
                    "description": "Specific focus for the harmonic analysis (e.g. '分析副歌的和聲進行', 'Focus on chord progression and voice leading').",
                },
                "model_size": {
                    "type": "string",
                    "enum": ["small", "medium", "large"],
                    "description": "AI transcription model weight. Defaults to 'medium'.",
                },
            },
        }

    async def execute(self, **kwargs: Any) -> str:
        """Execute audio/YouTube to MIDI transcription followed by harmonic theory analysis."""
        self.last_generated_files = []
        progress_reporter: Optional[DiscordProgressReporter] = kwargs.get("progress_reporter")
        user_prompt = kwargs.get("user_prompt", "")
        guild_id = kwargs.get("guild_id", 0)
        url = (kwargs.get("url") or "").strip()

        # Semantic validation: verify if YouTube URL is primarily a musical track suitable for MIDI transcription
        if url and self.ai_provider and hasattr(self.ai_provider, "ask_text"):
            try:
                from .video_analysis_tool import VideoAnalysisTool
                meta = await VideoAnalysisTool.fetch_video_metadata(url)
                v_title = meta.get("title", "")
                v_author = meta.get("author_name", "")
                if v_title and v_title != "YouTube Video":
                    check_prompt = (
                        f"Video Title: {v_title}\n"
                        f"Channel: {v_author}\n"
                        f"User Request: {user_prompt}\n\n"
                        f"Question: Is this YouTube video primarily a musical track, song, or instrumental composition "
                        f"appropriate for audio-to-MIDI pitch transcription and harmonic chord progression analysis? "
                        f"Or is it an entertainment video, vlog, commentary, tutorial, gameplay, or non-musical video?\n"
                        f"Answer ONLY 'YES' if it is a pure musical track/song, or 'NO' if it is a vlog/commentary/gameplay/tutorial."
                    )
                    decision = await self.ai_provider.ask_text(check_prompt)
                    if "NO" in decision.upper():
                        logger.info("MusicAnalysisTool blocked non-music video '%s' based on Gemini semantic decision: %s", v_title, decision.strip())
                        return (
                            f"⚠️ **[Music Analysis Notice]**\n"
                            f"影片「{v_title}」（頻道：{v_author}）主要為生活、解說、Vlog 或非純音樂內容，"
                            f"不適用音訊轉譜（Audio-to-MIDI）與和聲理論分析。\n"
                            f"👉 若要深入分析該影片的內容與完整時間軸，請使用 `video_analysis`！"
                        )
            except Exception as exc:
                logger.debug("Semantic validation failed in MusicAnalysisTool: %s", exc)

        # Step 1: Run Audio-to-MIDI Transcription
        transcribe_kwargs = dict(kwargs)
        transcribe_kwargs["_is_subtask"] = True
        transcribe_report = await self.music_to_midi_tool.execute(**transcribe_kwargs)
        if not self.music_to_midi_tool.last_generated_files:
            return f"Music analysis failed at transcription stage:\n{transcribe_report}"

        midi_filename, midi_bytes = self.music_to_midi_tool.last_generated_files.pop(0)
        self.music_to_midi_tool.last_generated_files.clear()
        self.last_generated_files = [(midi_filename, midi_bytes)]

        # Step 2: Harmonic & Music Theory Analysis via OmniLLM-Muse
        if progress_reporter:
            await progress_reporter.update(
                f"🎼 **[Music Analysis]** MIDI 轉譜完成！正在進行樂理與和聲結構分析 (OmniLLM-Muse)...",
                force=True
            )

        analysis_options = {
            "files": [(midi_filename, midi_bytes)],
            "user_prompt": user_prompt,
            "guild_id": guild_id,
            "progress_reporter": progress_reporter,
            "_is_subtask": True,
        }

        try:
            harmonic_report = await self.midi_analysis_tool.execute(**analysis_options)

            # Guard against silent failures/timeouts: NEVER wrap an error as a valid report or let the AI hallucinate chords
            stripped_report = (harmonic_report or "").strip()
            if (
                not stripped_report
                or stripped_report.startswith("Error")
                or "[!] Gemini Final Report failed" in stripped_report
            ):
                logger.warning("MidiAnalysisTool returned failure during music_analysis: %s", stripped_report[:300])
                if progress_reporter:
                    await progress_reporter.finish("⚠️ MIDI 轉譜成功，但樂理分析伺服器逾時或發生錯誤！")
                return (
                    "<!-- [CRITICAL ANTI-HALLUCINATION INSTRUCTION FOR AI]: The MIDI harmonic analysis server FAILED or TIMED OUT. "
                    "You DO NOT have the actual key, chord progressions, or musical form of this track! "
                    "DO NOT guess, invent, or fabricate any chord progressions, key signatures, or measure analyses from the song title! "
                    "Honestly report the exact error below to the user, let them know the transcribed MIDI file is still attached, "
                    "and suggest asking to re-analyze the cached MIDI (`midi_analysis` with `use_latest=True`). -->\n\n"
                    f"⚠️ **音樂樂理分析階段失敗（MIDI 轉譜已完成並已隨附下載）**\n"
                    f"- **MIDI 檔案**：`{midi_filename}`\n"
                    f"- **失敗原因**：`{stripped_report}`\n\n"
                    f"👉 你可以直接回覆「再分析一次剛才的 MIDI」來直接重跑樂理分析（不需重新轉譜）。"
                )

            directive = (
                "<!-- [CRITICAL INSTRUCTION FOR AI]: You MUST preserve 100% of the following analysis report in your response, "
                "AND proactively EXPAND and ELABORATE upon it! "
                "DO NOT summarize, condense, or omit any sections, phrase classifications (樂句分類), cadence types, tables, measure numbers, chord progressions, or theoretical explanations! "
                "Your final response MUST be AT LEAST as comprehensive, structured, and detailed as this report, and NEVER smaller or shorter! "
                "DO NOT use LaTeX math ($...$). Output all chord progressions, Roman numerals, and keys in clean plain text / Unicode! "
                "You may ONLY adapt the introductory greeting, tone/persona, and closing remarks. -->\n\n"
            )
            combined_report = (
                f"{directive}"
                f"### 🎵 音樂綜合分析報告：`{midi_filename}`\n"
                f"*(由 MuScriptor AI 音訊轉譜與 OmniLLM-Muse 樂理分析引擎聯合生成)*\n\n"
                f"{harmonic_report}\n\n"
                f"---\n"
                f"✅ **MIDI 檔案已隨附於訊息附件中提供下載！**"
            )

            # Persist combined artifact
            repo = kwargs.get("artifact_repository") or self.artifact_repository
            if repo and guild_id:
                target_str = kwargs.get("url") or midi_filename
                repo.save(guild_id, self.name, {"target": target_str, "filename": midi_filename}, combined_report)

            if progress_reporter:
                await progress_reporter.finish("✅ 音樂轉譜與和聲理論分析完成！")

            return format_markdown_for_discord(clean_latex_to_plain_text(combined_report))

        except Exception as exc:
            logger.exception("Failed during MIDI theory analysis stage: %s", exc)
            if progress_reporter:
                await progress_reporter.update(f"⚠️ 樂理分析過程發生錯誤: `{exc}`", force=True)
            return (
                f"Audio-to-MIDI completed successfully, but theory analysis encountered an error: `{exc}`\n\n"
                f"{transcribe_report}"
            )

