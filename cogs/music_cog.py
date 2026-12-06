from __future__ import annotations

import io
import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from services.tools.music_to_midi_tool import MusicToMidiTool
from services.tools.music_analysis_tool import MusicAnalysisTool
from services.tools.progress_reporter import DiscordProgressReporter
from services.tools.registry import ToolRegistry
from utils.discord_context import GuildContext

logger = logging.getLogger(__name__)


class MusicCog(commands.Cog, name="Music"):
    """Cog for AI Audio-to-MIDI transcription and harmonic theory analysis."""

    def __init__(self, bot: commands.Bot, tool_registry: ToolRegistry) -> None:
        self.bot = bot
        self.tool_registry = tool_registry

    @app_commands.command(
        name="music_to_midi",
        description="將音訊檔案 (MP3/WAV) 或 YouTube 影片網址轉成多軌 MIDI 檔案 (Transcribe Audio/YouTube to MIDI)",
    )
    @app_commands.describe(
        url="YouTube 影片或歌曲連結 (YouTube Video URL)",
        file="上傳音訊檔案 (.mp3, .wav, .m4a, .flac, .ogg)",
        model_size="AI 轉譜模型權重等級 (small, medium, large - 預設 medium)",
    )
    @app_commands.choices(
        model_size=[
            app_commands.Choice(name="Medium (推薦平衡版)", value="medium"),
            app_commands.Choice(name="Large (1.4B 最高精度版)", value="large"),
            app_commands.Choice(name="Small (極速版)", value="small"),
        ]
    )
    async def music_to_midi(
        self,
        interaction: discord.Interaction,
        url: Optional[str] = None,
        file: Optional[discord.Attachment] = None,
        model_size: Optional[str] = "medium",
    ) -> None:
        if not url and not file:
            await interaction.response.send_message(
                "⚠️ 請提供 YouTube 影片網址 (`url`) 或上傳音訊檔案 (`file`)！",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        guild_id = interaction.guild_id or (interaction.guild.id if interaction.guild else 0)

        tool: Optional[MusicToMidiTool] = self.tool_registry.get("music_to_midi")  # type: ignore
        if not tool:
            await interaction.followup.send("⚠️ `music_to_midi` 工具尚未就緒或未註冊。")
            return

        progress_reporter = DiscordProgressReporter(interaction=interaction)
        await progress_reporter.update("⏳ **[Audio-to-MIDI]** 正在連線 AudioMIDI Studio 啟動轉譜服務...", 0.0, force=True)

        exec_kwargs: dict[str, Any] = {
            "model_size": model_size or "medium",
            "progress_reporter": progress_reporter,
            "guild_id": guild_id,
        }

        if file:
            fbytes = await file.read()
            exec_kwargs["files"] = [(file.filename, fbytes)]
        if url:
            exec_kwargs["url"] = url.strip()

        try:
            report = await tool.execute(**exec_kwargs)
            from services.voice_playback import VoicePlaybackService
            report = VoicePlaybackService.strip_internal_directives(report)
            files = [
                discord.File(io.BytesIO(fbytes), filename=fname)
                for fname, fbytes in tool.last_generated_files
            ]
            tool.last_generated_files = []

            # If report is too long, split or send cleanly
            if len(report) > 1900:
                report = report[:1890] + "\n..."

            if files:
                await interaction.followup.send(content=report, files=files)
            else:
                await interaction.followup.send(content=report)
        except Exception as exc:
            logger.exception("Error in /music_to_midi command: %s", exc)
            await interaction.followup.send(f"⚠️ 轉譜過程發生錯誤: `{exc}`")

    @app_commands.command(
        name="music_analysis",
        description="全端音樂分析：音訊/YouTube 轉譜 MIDI + 符號樂理和聲理論分析 (Transcribe to MIDI + Music Theory Analysis)",
    )
    @app_commands.describe(
        url="YouTube 影片或歌曲連結 (YouTube Video URL)",
        file="上傳音訊檔案 (.mp3, .wav, .m4a, .flac, .ogg)",
        user_prompt="分析側重點或問題 (例如：分析副歌和弦進行、關注聲部導向)",
        model_size="AI 轉譜模型權重等級 (預設 medium)",
    )
    @app_commands.choices(
        model_size=[
            app_commands.Choice(name="Medium (推薦平衡版)", value="medium"),
            app_commands.Choice(name="Large (1.4B 最高精度版)", value="large"),
            app_commands.Choice(name="Small (極速版)", value="small"),
        ]
    )
    async def music_analysis(
        self,
        interaction: discord.Interaction,
        url: Optional[str] = None,
        file: Optional[discord.Attachment] = None,
        user_prompt: Optional[str] = "",
        model_size: Optional[str] = "medium",
    ) -> None:
        if not url and not file:
            await interaction.response.send_message(
                "⚠️ 請提供 YouTube 影片網址 (`url`) 或上傳音訊檔案 (`file`)！",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        guild_id = interaction.guild_id or (interaction.guild.id if interaction.guild else 0)

        tool: Optional[MusicAnalysisTool] = self.tool_registry.get("music_analysis")  # type: ignore
        if not tool:
            await interaction.followup.send("⚠️ `music_analysis` 工具尚未就緒或未註冊。")
            return

        progress_reporter = DiscordProgressReporter(interaction=interaction)
        await progress_reporter.update("⏳ **[Music Analysis]** 正在啟動 Audio-to-MIDI 轉譜管線...", 0.0, force=True)

        exec_kwargs: dict[str, Any] = {
            "model_size": model_size or "medium",
            "user_prompt": user_prompt or "",
            "progress_reporter": progress_reporter,
            "guild_id": guild_id,
        }

        if file:
            fbytes = await file.read()
            exec_kwargs["files"] = [(file.filename, fbytes)]
        if url:
            exec_kwargs["url"] = url.strip()

        try:
            report = await tool.execute(**exec_kwargs)
            from services.voice_playback import VoicePlaybackService
            report = VoicePlaybackService.strip_internal_directives(report)
            files = [
                discord.File(io.BytesIO(fbytes), filename=fname)
                for fname, fbytes in tool.last_generated_files
            ]
            tool.last_generated_files = []

            # Split content if needed
            chunks = []
            while len(report) > 1900:
                split_at = report.rfind("\n", 0, 1900)
                if split_at == -1:
                    split_at = 1900
                chunks.append(report[:split_at])
                report = report[split_at:].lstrip()
            if report:
                chunks.append(report)

            first_chunk = chunks[0] if chunks else "✅ 分析完成！"
            send_kwargs = {"content": first_chunk}
            if files:
                send_kwargs["files"] = files

            await interaction.followup.send(**send_kwargs)
            for c in chunks[1:]:
                if c.strip():
                    await interaction.followup.send(content=c)
        except Exception as exc:
            logger.exception("Error in /music_analysis command: %s", exc)
            await interaction.followup.send(f"⚠️ 音樂綜合分析過程發生錯誤: `{exc}`")

    @app_commands.command(
        name="youtube_download",
        description="從 YouTube 影片下載高品質 MP3 音訊 (320kbps) 或 MP4 影片檔案",
    )
    @app_commands.describe(
        url="YouTube 影片或歌曲網址 (YouTube URL)",
        format="下載媒體格式：mp3 (音訊) 或 mp4 (影片，預設 mp3)",
        quality="目標品質 (MP3: 320, 192 / MP4: 1080, 720, 480)",
    )
    @app_commands.choices(
        format=[
            app_commands.Choice(name="MP3 音訊 (高品質 320kbps)", value="mp3"),
            app_commands.Choice(name="MP4 影片 (高畫質 720p/1080p)", value="mp4"),
        ],
        quality=[
            app_commands.Choice(name="320 kbps (最高音質)", value="320"),
            app_commands.Choice(name="192 kbps (標準音質)", value="192"),
            app_commands.Choice(name="1080p (全高清影片)", value="1080"),
            app_commands.Choice(name="720p (高清影片)", value="720"),
        ]
    )
    async def youtube_download(
        self,
        interaction: discord.Interaction,
        url: str,
        format: Optional[str] = "mp3",
        quality: Optional[str] = None,
    ) -> None:
        url = (url or "").strip()
        if not url:
            await interaction.response.send_message("⚠️ 請提供有效的 YouTube 網址！", ephemeral=True)
            return

        await interaction.response.defer(thinking=True)
        guild_id = interaction.guild_id or (interaction.guild.id if interaction.guild else 0)

        tool = self.tool_registry.get("youtube_download")
        if not tool:
            await interaction.followup.send("⚠️ `youtube_download` 工具尚未註冊。")
            return

        progress_reporter = DiscordProgressReporter(interaction=interaction)
        media_fmt = (format or "mp3").lower()
        default_q = "320" if media_fmt == "mp3" else "720"
        target_q = quality or default_q

        try:
            report = await tool.execute(
                url=url,
                format=media_fmt,
                quality=target_q,
                guild_id=guild_id,
                progress_reporter=progress_reporter,
            )

            files = [
                discord.File(io.BytesIO(fbytes), filename=fname)
                for fname, fbytes in getattr(tool, "last_generated_files", [])
            ]
            tool.last_generated_files = []

            send_kwargs = {"content": report}
            if files:
                send_kwargs["files"] = files

            try:
                await interaction.followup.send(**send_kwargs)
            except discord.HTTPException as http_err:
                if http_err.status == 413 or getattr(http_err, "code", None) == 40005:
                    logger.warning("Discord rejected upload due to 413 Payload Too Large: %s", http_err)
                    await interaction.followup.send(
                        content=f"{report}\n\n⚠️ **上傳失敗**：檔案大小超出此 Discord 伺服器之上傳上限 (413 Payload Too Large)。"
                    )
                else:
                    raise
        except Exception as exc:
            logger.exception("Error in /youtube_download command: %s", exc)
            await interaction.followup.send(f"⚠️ 下載過程發生錯誤: `{exc}`")

    @app_commands.command(
        name="get_media",
        description="獲取本伺服器最近生成或下載的媒體檔案 (Get cached MIDI/audio/video file)",
    )
    @app_commands.describe(
        media_type="媒體類型 (midi, audio, video, 或 latest - 預設 midi)"
    )
    @app_commands.choices(
        media_type=[
            app_commands.Choice(name="MIDI 檔案 (.mid)", value="midi"),
            app_commands.Choice(name="音訊/音樂檔案 (.mp3/.wav)", value="audio"),
            app_commands.Choice(name="影片檔案 (.mp4)", value="video"),
            app_commands.Choice(name="最新媒體 (Any latest)", value="latest"),
        ]
    )
    async def get_media(
        self,
        interaction: discord.Interaction,
        media_type: Optional[str] = "midi",
    ) -> None:
        await interaction.response.defer(thinking=True)
        guild_id = interaction.guild_id or (interaction.guild.id if interaction.guild else 0)
        temp_service = getattr(self.bot, "temp_media_service", None)
        if not temp_service:
            await interaction.followup.send("⚠️ 暫存媒體服務未啟用。")
            return

        res = temp_service.get_latest_media(guild_id, media_type=media_type or "midi")
        if not res:
            await interaction.followup.send(f"⚠️ 本伺服器尚未有快取的 `{media_type}` 檔案。")
            return

        fname, fbytes, meta = res
        discord_file = discord.File(io.BytesIO(fbytes), filename=fname)
        size_kb = len(fbytes) / 1024
        await interaction.followup.send(
            content=f"📁 **檔案已成功取得：`{fname}`** ({size_kb:.1f} KB)",
            file=discord_file,
        )


async def setup(bot: commands.Bot) -> None:
    registry = getattr(bot, "tool_registry", None)
    if registry:
        await bot.add_cog(MusicCog(bot=bot, tool_registry=registry))

