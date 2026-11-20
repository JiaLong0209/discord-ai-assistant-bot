from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any, Dict, Optional
import urllib.parse
import urllib.request

from .base import BaseTool

if TYPE_CHECKING:
    from services.providers.base import BaseAIProvider
    from services.temp_media_service import TempMediaService
    from .artifact_repository import ToolArtifactRepository
    from .youtube_tool import YouTubeTool

logger = logging.getLogger(__name__)


class VideoAnalysisTool(BaseTool):
    """Tool for multimodal video understanding (visuals + audio + OCR + timeline) using Gemini."""

    def __init__(
        self,
        ai_provider: BaseAIProvider,
        artifact_repository: Optional[ToolArtifactRepository] = None,
        temp_media_service: Optional[TempMediaService] = None,
        youtube_tool: Optional[YouTubeTool] = None,
    ) -> None:
        self.ai_provider = ai_provider
        self.artifact_repository = artifact_repository
        self.temp_media_service = temp_media_service
        self.youtube_tool = youtube_tool

    @property
    def name(self) -> str:
        return "video_analysis"

    @property
    def description(self) -> str:
        return (
            "Analyze video content from a public YouTube URL or local/Discord video file (.mp4/.webm) "
            "using multimodal vision and audio understanding. Understands on-screen actions, slides, "
            "code, UI buttons, visual OCR text, sound effects, piano/music breakdowns, and produces detailed "
            "timestamped summaries even without subtitles. If the video is an educational or tutorial video "
            "discussing music theory, this tool analyzes the video directly without needing 'music_analysis'."
        )

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The YouTube video URL (e.g. https://www.youtube.com/watch?v=... or https://youtu.be/...)",
                },
                "filename": {
                    "type": "string",
                    "description": "Optional filename of a video file cached in the server's temp media or storage.",
                },
                "question": {
                    "type": "string",
                    "description": "Specific question or instruction for the video (e.g. 'what is written on the board at 02:15?', 'summarize key actions and timestamps').",
                },
            },
        }

    @staticmethod
    def extract_video_id(url: str) -> Optional[str]:
        """Extract the 11-character YouTube video ID from various URL formats."""
        if not url:
            return None
        patterns = [
            r"(?:v=|\/)([0-9A-Za-z_-]{11})(?:[&?]|$)",
            r"youtu\.be\/([0-9A-Za-z_-]{11})",
            r"embed\/([0-9A-Za-z_-]{11})",
            r"shorts\/([0-9A-Za-z_-]{11})",
        ]
        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                return match.group(1)
        return None

    @staticmethod
    async def fetch_video_metadata(url: str) -> Dict[str, str]:
        """Fetch video title and channel name via public YouTube oEmbed API."""
        oembed_url = f"https://www.youtube.com/oembed?url={urllib.parse.quote(url)}&format=json"

        def _sync_fetch() -> Dict[str, str]:
            try:
                req = urllib.request.Request(oembed_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    if resp.status == 200:
                        return json.loads(resp.read().decode("utf-8"))
            except Exception as exc:
                logger.debug("Failed to fetch oEmbed metadata for %s: %s", url, exc)
            return {}

        return await asyncio.to_thread(_sync_fetch)

    @staticmethod
    def is_music_content(title: str, author: str = "") -> bool:
        """Check if video title or channel suggests it is primarily a musical track/MV."""
        combined = f"{title} {author}".lower()
        non_music_keywords = [
            "vlog",
            "民宅",
            "廢墟",
            "實況",
            "遊戲",
            "教學",
            "開箱",
            "短片",
            "吐槽",
            "對決",
            "料理",
            "cooking",
            "podcast",
            "精華",
            "gameplay",
            "walkthrough",
            "tutorial",
        ]
        if any(nm in combined for nm in non_music_keywords):
            return False

        if author.strip().endswith("- Topic") or "vevo" in author.lower() or "records" in author.lower():
            return True

        music_keywords = [
            "official music video",
            "official video",
            "official audio",
            "music video",
            "mv",
            "feat.",
            "ft.",
            "prod.",
            "cover by",
            "bgm",
            "ost",
            "soundtrack",
            "remix",
            "original song",
            "作業用bgm",
            "vocaloid",
            "主題歌",
            "挿入歌",
            "作詞",
            "作曲",
            "編曲",
            "弾いてみた",
            "歌ってみた",
            "オリジナル曲",
        ]
        return any(mk in combined for mk in music_keywords)

    async def execute(self, **kwargs: Any) -> str:
        """Execute multimodal video analysis."""
        url: str = (kwargs.get("url") or "").strip()
        filename: str = (kwargs.get("filename") or "").strip()
        question: str = (kwargs.get("question") or "").strip()
        fast_transcript_only: bool = bool(kwargs.get("fast_transcript_only", False))
        guild_id: int = kwargs.get("guild_id", 0)
        repo = kwargs.get("artifact_repository") or self.artifact_repository
        progress_reporter: Optional[Any] = kwargs.get("progress_reporter")

        if not url and not filename:
            return "Error: Either 'url' (YouTube link) or 'filename' (video file) must be provided for video analysis."

        # Fast transcript mode requested
        if fast_transcript_only and url:
            if progress_reporter:
                await progress_reporter.update("⚡ **[Fast Transcript]** 正在快速提取影片字幕軌...", percent=40.0)
            if self.youtube_tool:
                logger.info("Fast transcript mode requested for %s", url)
                res = await self.youtube_tool.execute(url=url, guild_id=guild_id)
                if progress_reporter:
                    await progress_reporter.finish("✅ **[Fast Transcript]** 字幕提取完成！")
                return res
            return "Error: Fast transcript extraction is unavailable without YouTubeTool configured."

        # Case 1: YouTube URL
        if url:
            video_id = self.extract_video_id(url)
            if not video_id:
                return f"Error: Could not extract a valid YouTube video ID from '{url}'."

            canonical_url = f"https://www.youtube.com/watch?v={video_id}"

            # Check cache if no custom question
            if repo and guild_id and not question:
                cached_entries = repo.search(guild_id, query=video_id, limit=1)
                if cached_entries:
                    cached_art = repo.get(guild_id, cached_entries[0]["key"])
                    if cached_art and cached_art.full_output:
                        logger.info("Reusing cached VideoAnalysis artifact for %s (key=%s)", video_id, cached_art.key)
                        if progress_reporter:
                            await progress_reporter.finish("✅ **[Video Analysis]** 已自快取載入分析結果！")
                        return cached_art.full_output

            if progress_reporter:
                await progress_reporter.update("🎬 **[Video Analysis]** 正在連線解析 YouTube 詮釋資料...", percent=20.0)

            meta = await self.fetch_video_metadata(canonical_url)
            title = meta.get("title", "YouTube Video")
            author = meta.get("author_name", "Unknown Creator")

            if progress_reporter:
                await progress_reporter.update(f"👁️ **[Video Analysis]** 正在透過 Gemini 多模態模型分析影片視覺畫面與音訊：{title}...", percent=50.0)

            prompt = (
                f"你正在為 Discord 使用者深入解析這部 YouTube 影片：\n"
                f"- 影片標題：{title}\n"
                f"- 頻道：{author}\n\n"
            )
            if question:
                prompt += (
                    f"使用者提出的特定問題/分析指令：\n{question}\n\n"
                    f"請運用影片的畫面視覺資訊（包含畫面字卡、動作、表情、UI/程式碼）與音訊音效，"
                    f"明確標注對應的時間戳記 (MM:SS) 並給出詳盡解答。"
                )
            else:
                prompt += (
                    "請提供此影片的結構化深度分析（注意：即使影片無字幕，請利用多模態視覺與聲音完整理解）：\n"
                    "1. 📺 核心主題與背景情境\n"
                    "2. ⏱️ 詳細時間軸 (MM:SS) 記錄關鍵動作、轉折點與亮點\n"
                    "3. 👁️ 畫面關鍵細節與文字 (包含畫面中出現的字卡/程式碼/畫面動作/音效)\n"
                    "4. 💡 結論與精華摘要\n"
                    "請以清晰、排版優良的繁體中文 Markdown 回覆。"
                )

            analysis_result = await self.ai_provider.analyze_video(canonical_url, prompt=prompt)

            # Fallback to subtitle tool if URL multimodal analysis encountered an error
            if analysis_result.startswith("Error") and self.youtube_tool:
                logger.warning("Multimodal video analysis failed, falling back to YouTubeTool: %s", analysis_result)
                if progress_reporter:
                    await progress_reporter.update("⚠️ 多模態分析暫時受限，切換為字幕提取 Fallback...", percent=80.0)
                fallback_result = await self.youtube_tool.execute(url=canonical_url, guild_id=guild_id)
                if progress_reporter:
                    await progress_reporter.finish("✅ **[Video Analysis]** 字幕備援分析完成！")
                return f"{analysis_result}\n\n[Fallback Subtitle Analysis]:\n{fallback_result}"

            report = (
                f"### 🎬 影片多模態視覺音訊分析：[{title}]({canonical_url})\n"
                f"- **頻道/創作者**：{author}\n"
                f"- **影片 ID**：`{video_id}`\n\n"
                f"{analysis_result}"
            )

            if self.is_music_content(title, author):
                report += (
                    "\n\n> 💡 **音樂進階提示**：本影片為音樂/歌曲內容。若需要生成該曲目的和聲進行 (Chord Progression)、"
                    "調性架構分析或轉出 MIDI 檔，可直接對我說「分析這首歌的和弦」或使用 `/music_analysis`！"
                )

            if repo and guild_id:
                try:
                    repo.save(
                        guild_id=guild_id,
                        tool_name="video_analysis",
                        args={"url": canonical_url, "video_id": video_id, "question": question},
                        output=report,
                    )
                except Exception as exc:
                    logger.warning("Failed to save artifact for video_analysis: %s", exc)

            if progress_reporter:
                await progress_reporter.finish("✅ **[Video Analysis]** 影片多模態視覺音訊分析完成！")

            return report

        # Case 2: Local Video File / Discord Attachment
        if progress_reporter:
            await progress_reporter.update(f"📁 **[Video Analysis]** 正在尋找影片檔案：`{filename}`...", percent=20.0)

        target_path: Optional[Path] = None
        target_bytes: Optional[bytes] = None

        if self.temp_media_service and guild_id:
            media_info = self.temp_media_service.get_latest_media(guild_id, media_type="video", filename=filename)
            if media_info:
                fname, fbytes, _ = media_info
                filename = fname
                target_bytes = fbytes

        if not target_bytes and Path(filename).exists():
            target_path = Path(filename)

        if not target_bytes and not target_path:
            return f"Error: Could not locate video file '{filename}' in server media cache or disk."

        if progress_reporter:
            await progress_reporter.update(f"📤 **[Video Analysis]** 正在上傳影片至 Gemini API 進行多模態推理...", percent=50.0)

        prompt = (
            f"你正在為 Discord 使用者深度分析此本地/上傳影片檔案 (`{filename}`)：\n\n"
        )
        if question:
            prompt += f"使用者特定問題：{question}\n請結合畫面與聲音，標注時間戳 (MM:SS) 回答。"
        else:
            prompt += (
                "請提供結構化深度分析：\n"
                "1. 核心主題與情境\n"
                "2. 詳細時間軸 (MM:SS) 記錄關鍵動作與畫面事件\n"
                "3. 畫面文字 (OCR) 與視覺亮點\n"
                "4. 結論摘要\n"
                "以繁體中文 Markdown 格式回答。"
            )

        source: Any = target_path if target_path else target_bytes
        analysis_result = await self.ai_provider.analyze_video(source, prompt=prompt, filename=filename)

        if progress_reporter:
            await progress_reporter.finish("✅ **[Video Analysis]** 影片多模態分析完成！")

        report = (
            f"### 📹 影片檔案多模態分析：`{filename}`\n\n"
            f"{analysis_result}"
        )

        if repo and guild_id:
            try:
                repo.save(
                    guild_id=guild_id,
                    tool_name="video_analysis",
                    args={"filename": filename, "question": question},
                    output=report,
                )
            except Exception as exc:
                logger.warning("Failed to save artifact for video_analysis: %s", exc)

        return report
