from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import aiohttp

from .base import BaseTool
from .progress_reporter import DiscordProgressReporter

logger = logging.getLogger(__name__)


class MusicToMidiTool(BaseTool):
    """Tool for converting audio files or YouTube video URLs into symbolic MIDI (.mid) via AudioMIDI Studio."""

    def __init__(
        self,
        api_url: str = "http://127.0.0.1:19198",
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
        return "music_to_midi"

    @property
    def description(self) -> str:
        return (
            "Convert audio files (.mp3, .wav, .m4a, .flac, .ogg) or YouTube video URLs into multi-instrument "
            "symbolic MIDI (.mid) files using MuScriptor AI transcription. Returns the downloadable MIDI file "
            "and estimated tempo, meter, and key analytics."
        )

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "YouTube video or track URL to transcribe into MIDI.",
                },
                "file_path": {
                    "type": "string",
                    "description": "Optional local path to an audio file (.mp3, .wav, .flac, etc.).",
                },
                "model_size": {
                    "type": "string",
                    "enum": ["small", "medium", "large"],
                    "description": "AI model size for transcription. Defaults to 'medium'.",
                },
                "time_signature": {
                    "type": "string",
                    "description": "Optional meter hint/override (e.g. 'auto', '4/4', '3/4', '6/8'). Defaults to 'auto'.",
                },
            },
        }

    async def _transcribe_stream(
        self,
        endpoint: str,
        form_or_json: Union[aiohttp.FormData, dict],
        is_json: bool,
        progress_reporter: Optional[DiscordProgressReporter] = None,
    ) -> Dict[str, Any]:
        """Stream SSE from AudioMIDI Studio and capture final transcription_complete event."""
        url = f"{self.api_url}{endpoint}"
        req_timeout = aiohttp.ClientTimeout(total=self.timeout)

        final_result: Optional[Dict[str, Any]] = None

        async with aiohttp.ClientSession() as session:
            post_kwargs: dict[str, Any] = {"timeout": req_timeout}
            if is_json:
                post_kwargs["json"] = form_or_json
            else:
                post_kwargs["data"] = form_or_json

            async with session.post(url, **post_kwargs) as resp:
                if resp.status != 200:
                    err_text = await resp.text()
                    raise RuntimeError(f"HTTP {resp.status} from AudioMIDI Studio: {err_text}")

                buffer = ""
                async for chunk in resp.content.iter_any():
                    buffer += chunk.decode("utf-8", errors="replace")
                    while "\n\n" in buffer:
                        raw_event, buffer = buffer.split("\n\n", 1)
                        for line in raw_event.splitlines():
                            line_str = line.strip()
                            if line_str.startswith("data:"):
                                data_str = line_str[5:].strip()
                                if not data_str:
                                    continue
                                try:
                                    event = json.loads(data_str)
                                except Exception:
                                    continue

                                ev_type = event.get("type")
                                if ev_type == "error":
                                    raise RuntimeError(f"AudioMIDI Studio Error: {event.get('message')}")

                                if progress_reporter:
                                    if ev_type == "download_progress":
                                        pct = float(event.get("percent", 0.0))
                                        await progress_reporter.update("📥 下載 YouTube 音訊中...", pct * 0.2)
                                    elif ev_type == "audio_ready":
                                        title = event.get("title", "")
                                        await progress_reporter.update(f"🎵 音訊已就緒 ({title[:30]})，AI 正在分析音軌...", 22.0, force=True)
                                    elif ev_type == "progress":
                                        comp = int(event.get("completed", 0))
                                        tot = int(event.get("total", 1)) or 1
                                        pct = 20.0 + (comp / tot) * 75.0
                                        await progress_reporter.update(f"🧠 AI 樂器轉譜中... (小節 {comp}/{tot})", pct)

                                if ev_type == "transcription_complete":
                                    final_result = event
                                    if progress_reporter:
                                        await progress_reporter.update("✅ AI 轉譜完成！正在打包 MIDI 檔案...", 100.0, force=True)

        if not final_result:
            raise RuntimeError("AudioMIDI Studio SSE stream closed without yielding transcription_complete.")

        return final_result

    async def execute(self, **kwargs: Any) -> str:
        """Execute audio or YouTube to MIDI transcription."""
        self.last_generated_files = []
        progress_reporter: Optional[DiscordProgressReporter] = kwargs.get("progress_reporter")
        model_size = kwargs.get("model_size", "medium")
        time_sig = kwargs.get("time_signature", "auto")
        url = kwargs.get("url")

        # 1. Determine input source: YouTube URL or Audio File
        audio_file_payload: Optional[Tuple[str, bytes]] = None
        if "files" in kwargs and kwargs["files"]:
            audio_file_payload = kwargs["files"][0]
        elif "file_bytes" in kwargs and "filename" in kwargs:
            audio_file_payload = (kwargs["filename"], kwargs["file_bytes"])
        elif "file_path" in kwargs and kwargs["file_path"]:
            p = Path(kwargs["file_path"])
            if not p.is_file():
                return f"Error: Audio file not found at: {kwargs['file_path']}"
            with open(p, "rb") as f:
                audio_file_payload = (p.name, f.read())

        try:
            if url and not audio_file_payload:
                # YouTube Transcription
                if progress_reporter:
                    await progress_reporter.update("⏳ 正在連線至 AudioMIDI Studio 啟動 YouTube 轉譜...", 2.0, force=True)

                payload = {
                    "url": str(url).strip(),
                    "model_size": model_size,
                    "time_signature": time_sig,
                    "device": "auto",
                }
                result = await self._transcribe_stream(
                    "/transcribe/youtube",
                    payload,
                    is_json=True,
                    progress_reporter=progress_reporter,
                )
                source_label = f"YouTube: {url}"
            elif audio_file_payload:
                # Audio File Transcription
                fname, fbytes = audio_file_payload
                if progress_reporter:
                    await progress_reporter.update(f"⏳ 正在上傳音訊 `{fname}` 至 AudioMIDI Studio 轉譜中...", 5.0, force=True)

                form = aiohttp.FormData()
                form.add_field("file", io.BytesIO(fbytes), filename=fname, content_type="audio/mpeg")
                form.add_field("model_size", model_size)
                form.add_field("time_signature", time_sig)
                form.add_field("device", "auto")

                result = await self._transcribe_stream(
                    "/transcribe",
                    form,
                    is_json=False,
                    progress_reporter=progress_reporter,
                )
                source_label = f"音訊檔案: `{fname}`"
            else:
                return "Error: No YouTube URL or audio file provided. Please provide a YouTube link or attach an MP3/WAV file."

            # 2. Extract MIDI bytes from base64 response: prioritize quantized_midi
            b64_quant = result.get("quantized_midi")
            if b64_quant:
                midi_bytes = base64.b64decode(b64_quant)
                base_name = result.get("midi_filename") or "transcription.mid"
                stem = re.sub(r"(\.mid|_quantized\.mid)$", "", base_name)
                midi_filename = f"{stem}_quantized.mid"
            else:
                b64_midi = result.get("data", "")
                if not b64_midi:
                    return "Error: AudioMIDI Studio returned empty MIDI data."
                midi_bytes = base64.b64decode(b64_midi)
                midi_filename = result.get("midi_filename") or "transcription.mid"
                if not midi_filename.endswith(".mid"):
                    midi_filename = f"{midi_filename}.mid"

            # Register generated file for Discord attachment
            self.last_generated_files = [(midi_filename, midi_bytes)]

            # Save to TempMediaService if available
            guild_id = kwargs.get("guild_id", 0)
            temp_service = kwargs.get("temp_media_service") or self.temp_media_service
            if temp_service and guild_id:
                try:
                    temp_service.save_midi(guild_id, midi_filename, midi_bytes, source=source_label)
                except Exception as exc:
                    logger.warning("Failed to save MIDI to temp_media_service: %s", exc)

            # 3. Extract analytics metadata
            beat_grid = result.get("beat_grid") or {}
            analysis = result.get("analysis") or {}
            notes_meta = analysis.get("notes") or {}
            tonality_meta = analysis.get("tonality") or {}

            bpm_val = beat_grid.get("bpm")
            bpm_str = f"{bpm_val:.1f} BPM" if bpm_val else "自動偵測"
            time_sig_str = beat_grid.get("time_signature") or "4/4"
            key_str = tonality_meta.get("estimated_key") or "自動推定"
            notes_count = notes_meta.get("total_count") or len(midi_bytes) // 3

            report = (
                f"### 🎹 Audio-to-MIDI 轉譜報告：`{midi_filename}`\n"
                f"- **來源**：{source_label}\n"
                f"- **速度 (BPM)**：{bpm_str}\n"
                f"- **拍號 (Meter)**：{time_sig_str}\n"
                f"- **推定調性 (Key)**：{key_str}\n"
                f"- **轉譜音符數**：{notes_count} notes\n\n"
                f"✅ **MIDI 檔案已生成並作為附件發送！**\n"
                f"你可以直接下載該 `.mid` 檔案，並在 FL Studio, Logic Pro, Ableton, MuseScore 或任一 DAW 中開啟編輯。"
            )

            # Persist to repository
            repo = kwargs.get("artifact_repository") or self.artifact_repository
            guild_id = kwargs.get("guild_id", 0)
            if repo and guild_id:
                repo.save(guild_id, self.name, {"target": source_label, "filename": midi_filename}, report)

            if progress_reporter and not kwargs.get("_is_subtask"):
                await progress_reporter.finish("✅ 音樂轉譜完成！正在發送 MIDI 檔案...")

            return report

        except Exception as exc:
            logger.exception("Failed to execute MusicToMidiTool: %s", exc)
            if progress_reporter:
                await progress_reporter.update(f"⚠️ 轉譜過程發生錯誤: `{exc}`", force=True)
            return f"Error executing music-to-midi: {exc}"

