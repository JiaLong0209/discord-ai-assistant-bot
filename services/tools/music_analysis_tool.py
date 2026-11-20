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
    ) -> None:
        self.music_to_midi_tool = music_to_midi_tool
        self.midi_analysis_tool = midi_analysis_tool
        self.artifact_repository = artifact_repository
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
        }

        try:
            harmonic_report = await self.midi_analysis_tool.execute(**analysis_options)
            directive = (
                "<!-- [CRITICAL INSTRUCTION FOR AI]: You MUST preserve 100% of the following analysis report in your response. "
                "DO NOT summarize, condense, or omit any sections, tables, measure numbers, chord progressions, or theoretical explanations! "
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

