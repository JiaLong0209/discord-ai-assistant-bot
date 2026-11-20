from __future__ import annotations

import io
import logging
from pathlib import Path
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from services.ai_responder import AIResponder
from services.voice_playback import VoicePlaybackService
from services.tools.registry import ToolRegistry
from services.tools.web_search_tool import WebSearchTool
from services.tools.fetch_url_tool import FetchUrlTool
from services.tools.youtube_tool import YouTubeTool
from services.tools.video_analysis_tool import VideoAnalysisTool
from services.tools.image_search_tool import ImageSearchTool
from services.tools.image_crawl_tool import ImageCrawlTool
from services.tools.progress_reporter import DiscordProgressReporter

logger = logging.getLogger(__name__)


class ToolsCog(commands.Cog, name="Tools"):
    """Cog for explicit web search, URL reading, YouTube analysis, and tool artifact recall."""

    def __init__(
        self,
        bot: commands.Bot,
        responder: AIResponder,
        playback_service: VoicePlaybackService,
        tool_registry: ToolRegistry
    ) -> None:
        self.bot = bot
        self.responder = responder
        self.playback_service = playback_service
        self.tool_registry = tool_registry

    @app_commands.command(
        name="search",
        description="Search the live web using DuckDuckGo and get an AI-summarized briefing with sources."
    )
    @app_commands.describe(query="Keywords or search query")
    async def search_command(self, interaction: discord.Interaction, query: str) -> None:
        await interaction.response.defer(thinking=True)
        reporter = DiscordProgressReporter(interaction=interaction)
        await reporter.update(f"🔍 **[Web Search]** 正在透過 DuckDuckGo 檢索即時資料：`{query}`...", percent=25.0, force=True)

        search_tool: Optional[WebSearchTool] = self.tool_registry.get("web_search")  # type: ignore
        if not search_tool:
            await interaction.followup.send("Web search tool is not available.")
            return

        raw_results = await search_tool.execute(query=query, progress_reporter=reporter)
        if "No search results found" in raw_results or raw_results.startswith("Error"):
            await interaction.followup.send(raw_results)
            return

        await reporter.update(f"🤖 **[AI Summary]** 正在彙整搜尋結果並生成結構化摘要...", percent=70.0, force=True)
        summary_prompt = (
            f"You are a helpful research assistant. Based on the following live web search results for '{query}', "
            f"provide a well-structured, clear summary answering the topic thoroughly. "
            f"Always cite the source titles with their markdown links.\n\n"
            f"{raw_results}"
        )
        answer = await self.responder.ai_provider.ask_text(summary_prompt)
        await reporter.finish(f"✅ **[Web Search]** 搜尋與彙整完成！")

        guild_id = interaction.guild_id if interaction.guild else 0
        user_name = interaction.user.display_name
        bot_name = self.bot.user.name
        if guild_id and self.responder and self.responder.history_manager:
            self.responder.history_manager.add_user_message(guild_id, user_name, f"/search {query}")
            preview = raw_results.strip()
            if len(preview) > 500:
                preview = preview[:500] + "... (truncated)"
            self.responder.history_manager.add_assistant_message(
                guild_id, bot_name, f"[Tool: web_search '{query}' -> {preview}]\n\n{answer}"
            )

        # Persist artifact in repository if available
        repo = getattr(self.tool_registry, "artifact_repository", None)
        if repo and guild_id:
            try:
                repo.save(guild_id=guild_id, tool_name="web_search", args={"query": query}, output=raw_results)
            except Exception as exc:
                logger.warning("Failed to save artifact for /search: %s", exc)

        await self.playback_service.play_or_reply(
            interaction=interaction,
            answer=answer[: self.responder.ai_provider.max_len],
            attach_audio_file=False,
            mention_user=True
        )

    @app_commands.command(
        name="browse",
        description="Fetch readable text from a webpage and get an AI analysis or summary."
    )
    @app_commands.describe(
        url="The full web URL to browse (http:// or https://)",
        prompt="Optional custom instructions for what to focus on or summarize"
    )
    async def browse_command(
        self,
        interaction: discord.Interaction,
        url: str,
        prompt: Optional[str] = None
    ) -> None:
        await interaction.response.defer(thinking=True)
        reporter = DiscordProgressReporter(interaction=interaction)
        await reporter.update(f"🌐 **[Web Browse]** 正在抓取網頁內容：{url}...", percent=25.0, force=True)

        fetch_tool: Optional[FetchUrlTool] = self.tool_registry.get("fetch_url")  # type: ignore
        if not fetch_tool:
            await interaction.followup.send("Web browser tool is not available.")
            return

        raw_content = await fetch_tool.execute(url=url, progress_reporter=reporter)
        if raw_content.startswith("Error"):
            await interaction.followup.send(raw_content)
            return

        await reporter.update("🤖 **[AI Summary]** 正在深入解析網頁重點與結構...", percent=70.0, force=True)
        instruction = prompt.strip() if prompt else "Summarize this article, highlighting key arguments, findings, and takeaways."
        analysis_prompt = (
            f"User instruction: {instruction}\n\n"
            f"Here is the webpage content:\n"
            f"{raw_content}"
        )
        answer = await self.responder.ai_provider.ask_text(analysis_prompt)
        await reporter.finish("✅ **[Web Browse]** 網頁內容分析完成！")

        guild_id = interaction.guild_id if interaction.guild else 0
        user_name = interaction.user.display_name
        bot_name = self.bot.user.name
        if guild_id and self.responder and self.responder.history_manager:
            self.responder.history_manager.add_user_message(guild_id, user_name, f"/browse {url}")
            preview = raw_content.strip()
            if len(preview) > 500:
                preview = preview[:500] + "... (truncated)"
            self.responder.history_manager.add_assistant_message(
                guild_id, bot_name, f"[Tool: fetch_url '{url}' -> {preview}]\n\n{answer}"
            )

        repo = getattr(self.tool_registry, "artifact_repository", None)
        if repo and guild_id:
            try:
                repo.save(guild_id=guild_id, tool_name="fetch_url", args={"url": url}, output=raw_content)
            except Exception as exc:
                logger.warning("Failed to save artifact for /browse: %s", exc)

        await self.playback_service.play_or_reply(
            interaction=interaction,
            answer=answer[: self.responder.ai_provider.max_len],
            attach_audio_file=False,
            mention_user=True
        )

    @app_commands.command(
        name="video_analysis",
        description="分析影片內容：支援 YouTube 網址或上傳影片 (多模態視覺音訊理解 / 快速字幕)"
    )
    @app_commands.describe(
        url="YouTube 影片連結 (youtube.com/watch?v=... 或 youtu.be/...)",
        video_file="上傳影片檔案 (.mp4, .webm, .mov)",
        prompt="指定提問或重點分析要求 (例如：時間軸摘要、畫面細節提問)",
        fast_transcript_only="是否僅爬取純文字字幕 (極速模式，預設 False 多模態視覺音訊理解)"
    )
    async def video_analysis_command(
        self,
        interaction: discord.Interaction,
        url: Optional[str] = None,
        video_file: Optional[discord.Attachment] = None,
        prompt: Optional[str] = None,
        fast_transcript_only: bool = False
    ) -> None:
        await interaction.response.defer(thinking=True)
        reporter = DiscordProgressReporter(interaction=interaction)
        await reporter.update("🎬 **[Video Analysis]** 正在初始化影片分析環境...", percent=10.0, force=True)

        video_tool: Optional[VideoAnalysisTool] = self.tool_registry.get("video_analysis")  # type: ignore
        if not video_tool:
            await interaction.followup.send("Video analysis tool is not available.")
            return

        if not url and not video_file:
            await interaction.followup.send("請提供 YouTube 影片連結 (`url`) 或上傳影片檔案 (`video_file`)。")
            return

        guild_id = interaction.guild_id if interaction.guild else 0
        user_name = interaction.user.display_name
        bot_name = self.bot.user.name

        if video_file:
            raw_bytes = await video_file.read()
            temp_service = getattr(video_tool, "temp_media_service", None)
            saved_fname = video_file.filename
            if temp_service and guild_id:
                try:
                    temp_service.save_media(
                        guild_id=guild_id,
                        filename=video_file.filename,
                        media_bytes=raw_bytes,
                        media_type="video",
                        metadata={"source": "upload", "author": user_name}
                    )
                except Exception as cache_exc:
                    logger.warning("Failed to cache uploaded video: %s", cache_exc)

            analysis_report = await video_tool.execute(
                filename=saved_fname,
                question=prompt or "",
                guild_id=guild_id,
                progress_reporter=reporter,
            )
        else:
            analysis_report = await video_tool.execute(
                url=url,
                question=prompt or "",
                fast_transcript_only=fast_transcript_only,
                guild_id=guild_id,
                progress_reporter=reporter,
            )

        if analysis_report.startswith("Error"):
            await interaction.followup.send(analysis_report)
            return

        if guild_id and self.responder and self.responder.history_manager:
            query_str = f"/video_analysis url={url or ''} file={getattr(video_file, 'filename', '')} fast={fast_transcript_only}"
            self.responder.history_manager.add_user_message(guild_id, user_name, query_str)
            preview = analysis_report.strip()
            if len(preview) > 500:
                preview = preview[:500] + "... (truncated)"
            self.responder.history_manager.add_assistant_message(
                guild_id, bot_name, f"[Tool: video_analysis -> {preview}]\n\n{analysis_report}"
            )

        await self.playback_service.play_or_reply(
            interaction=interaction,
            answer=analysis_report[: self.responder.ai_provider.max_len],
            attach_audio_file=False,
            mention_user=True
        )

    @app_commands.command(
        name="image_search",
        description="Search for images, drawing pose references, artwork, or photos on the web."
    )
    @app_commands.describe(
        query="Keywords describing the images to find (e.g. 'drawing pose reference', 'anime landscape')",
        max_results="Number of image results to return (1 to 10, default 5)"
    )
    async def image_search_command(
        self,
        interaction: discord.Interaction,
        query: str,
        max_results: int = 5
    ) -> None:
        await interaction.response.defer(thinking=True)
        reporter = DiscordProgressReporter(interaction=interaction)
        await reporter.update(f"🖼️ **[Image Search]** 正在搜尋圖片素材：`{query}`...", percent=35.0, force=True)

        img_tool: Optional[ImageSearchTool] = self.tool_registry.get("image_search")  # type: ignore
        if not img_tool:
            await interaction.followup.send("Image search tool is not available.")
            return

        guild_id = interaction.guild_id if interaction.guild else 0
        raw_results = await img_tool.execute(query=query, max_results=max_results, guild_id=guild_id, progress_reporter=reporter)
        await self.playback_service.play_or_reply(
            interaction=interaction,
            answer=raw_results,
            attach_audio_file=False,
            mention_user=True
        )

    @app_commands.command(
        name="crawl_images",
        description="Crawl and extract direct image URLs from a specific webpage."
    )
    @app_commands.describe(
        url="The webpage URL to crawl images from",
        max_images="Maximum number of images to extract (1 to 15, default 8)"
    )
    async def crawl_images_command(
        self,
        interaction: discord.Interaction,
        url: str,
        max_images: int = 8
    ) -> None:
        await interaction.response.defer(thinking=True)
        reporter = DiscordProgressReporter(interaction=interaction)
        await reporter.update(f"🕷️ **[Image Crawl]** 正在連線爬取網頁圖片：{url}...", percent=35.0, force=True)

        crawl_tool: Optional[ImageCrawlTool] = self.tool_registry.get("crawl_images")  # type: ignore
        if not crawl_tool:
            await interaction.followup.send("Image crawl tool is not available.")
            return

        guild_id = interaction.guild_id if interaction.guild else 0
        raw_results = await crawl_tool.execute(url=url, max_images=max_images, guild_id=guild_id, progress_reporter=reporter)
        await self.playback_service.play_or_reply(
            interaction=interaction,
            answer=raw_results,
            attach_audio_file=False,
            mention_user=True
        )

    @app_commands.command(
        name="recall",
        description="Recall past tool execution results (web search, webpage browse, YouTube) by query or key."
    )
    @app_commands.describe(
        query="Keywords or topic to search in past tool history (e.g. '台積電', '沈伯洋')",
        key="Optional exact artifact key"
    )
    async def recall_command(
        self,
        interaction: discord.Interaction,
        query: Optional[str] = None,
        key: Optional[str] = None
    ) -> None:
        await interaction.response.defer(thinking=True, ephemeral=True)
        recall_tool = self.tool_registry.get("recall_tool_result")
        if not recall_tool:
            await interaction.followup.send("Recall tool is not available.")
            return

        guild_id = interaction.guild_id if interaction.guild else 0
        result = await recall_tool.execute(query=query, key=key, guild_id=guild_id)
        if len(result) > 1900:
            result = result[:1900] + "\n\n*(Content truncated)*"
        await interaction.followup.send(result, ephemeral=True)

    @app_commands.command(
        name="tool_artifacts",
        description="List recent tool execution records stored for this server."
    )
    @app_commands.describe(limit="Number of records to list (default 10)")
    async def tool_artifacts_command(
        self,
        interaction: discord.Interaction,
        limit: int = 10
    ) -> None:
        await interaction.response.defer(thinking=True, ephemeral=True)
        repo = getattr(self.tool_registry, "artifact_repository", None)
        if not repo:
            await interaction.followup.send("Tool artifact repository is not available.")
            return

        guild_id = interaction.guild_id if interaction.guild else 0
        recent = repo.list_recent(guild_id, limit=limit)
        if not recent:
            await interaction.followup.send("No tool execution records stored for this server yet.")
            return

        lines = [f"📂 **Stored Tool Artifacts for this Server ({len(recent)} entries)**:"]
        for r in recent:
            lines.append(f"• `{r.get('key')}` ({r.get('timestamp')}) | `{r.get('tool')}`: {r.get('summary')}")
        lines.append("\n*Tip: Use `/recall query: <keyword>` or ask the AI directly to retrieve details.*")
        msg = "\n".join(lines)
        if len(msg) > 1900:
            msg = msg[:1900] + "..."
        await interaction.followup.send(msg, ephemeral=True)

    @app_commands.command(
        name="midi_analysis",
        description="Analyze a MIDI file for harmonic progression, Roman numeral chords, and structure."
    )
    @app_commands.describe(
        file="The MIDI file to analyze (.mid or .midi)",
        prompt="Optional custom focus instructions (e.g. '重點分析和聲進行與調性轉移')"
    )
    async def midi_analysis_command(
        self,
        interaction: discord.Interaction,
        file: discord.Attachment,
        prompt: Optional[str] = None
    ) -> None:
        await interaction.response.defer(thinking=True)
        fname = (file.filename or "").lower()
        if not fname.endswith((".mid", ".midi")):
            await interaction.followup.send("⚠️ Please upload a valid MIDI file (`.mid` or `.midi`).")
            return

        file_bytes = await file.read()
        guild_id = interaction.guild_id if interaction.guild else 0
        user_name = interaction.user.display_name

        report = await self.tool_registry.execute(
            "midi_analysis",
            files=[(file.filename, file_bytes)],
            user_prompt=prompt or "",
            guild_id=guild_id
        )

        stem = Path(file.filename).stem
        md_file = discord.File(
            io.BytesIO(report.encode("utf-8")),
            filename=f"{stem}_analysis.md"
        )

        await self.playback_service.play_or_reply(
            interaction=interaction,
            answer=report,
            attach_audio_file=False,
            mention_user=True,
            extra_files=[md_file]
        )

    @app_commands.command(
        name="data_analysis",
        description="執行資料分析、統計計算或生成視覺化圖表 (Data analysis, statistics, and chart plotting)"
    )
    @app_commands.describe(
        query="數據分析或圖表繪製需求 (例如: 分析臺灣各縣市人口並畫成長條圖)",
        file="選填：上傳要分析的資料檔案 (.csv, .xlsx, .json, .txt)"
    )
    async def data_analysis_command(
        self,
        interaction: discord.Interaction,
        query: str,
        file: Optional[discord.Attachment] = None
    ) -> None:
        await interaction.response.defer(thinking=True)
        guild_id = interaction.guild_id or (interaction.guild.id if interaction.guild else 0)

        prompt = query.strip()
        if file:
            try:
                file_bytes = await file.read()
                temp_service = getattr(self.bot, "temp_media_service", None)
                if temp_service:
                    temp_service.save_media(guild_id, file.filename, file_bytes, media_type="file")
                prompt = (
                    f"[User attached data file: '{file.filename}' ({len(file_bytes)} bytes)]\n"
                    f"{prompt}"
                )
            except Exception as exc:
                logger.warning("Failed to read attached data file %s: %s", file.filename, exc)

        answer = await self.responder.get_answer(
            interaction,
            prompt,
            add_to_history=True
        )

        generated_files = self.responder.get_and_clear_generated_files()
        await self.playback_service.play_or_reply(
            interaction=interaction,
            answer=answer,
            attach_audio_file=False,
            mention_user=True,
            extra_files=generated_files
        )


async def setup(bot: commands.Bot) -> None:
    responder = getattr(bot, "ai_responder", None)
    playback = getattr(bot, "playback_service", None)
    tool_registry = getattr(bot, "tool_registry", None)
    if responder and playback and tool_registry:
        await bot.add_cog(ToolsCog(
            bot=bot,
            responder=responder,
            playback_service=playback,
            tool_registry=tool_registry
        ))
        logger.info("Loaded ToolsCog successfully.")
