from __future__ import annotations

import logging
import os
import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple
import urllib.parse

import aiohttp

from .base import BaseTool
from .progress_reporter import DiscordProgressReporter
from services.media_compressor import MediaCompressor, MAX_DISCORD_FILE_BYTES

if TYPE_CHECKING:
    from .artifact_repository import ToolArtifactRepository

logger = logging.getLogger(__name__)


class YouTubeDownloadTool(BaseTool):
    """Tool for downloading high-quality audio (MP3) or video (MP4) from YouTube via AudioMIDI Studio."""

    def __init__(
        self,
        api_url: str = "http://127.0.0.1:19198",
        timeout: float = 300.0,
        artifact_repository: Optional[ToolArtifactRepository] = None,
    ) -> None:
        self.api_url = api_url.rstrip("/")
        self.timeout = timeout
        self.artifact_repository = artifact_repository
        self.last_generated_files: List[Tuple[str, bytes]] = []

    @property
    def name(self) -> str:
        return "youtube_download"

    @property
    def description(self) -> str:
        return (
            "Download high quality audio (.mp3) or video (.mp4) directly from a YouTube URL via AudioMIDI Studio. "
            "Use this tool whenever the user asks to download music, songs, audio, MP3, or MP4 video from YouTube."
        )

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "YouTube video or track URL to download.",
                },
                "format": {
                    "type": "string",
                    "enum": ["mp3", "mp4"],
                    "description": "Output media format: 'mp3' for audio only (320kbps), or 'mp4' for video.",
                    "default": "mp3",
                },
                "quality": {
                    "type": "string",
                    "description": "Target quality: audio bitrate ('192', '320') or video resolution ('480', '720', '1080'). Defaults to '320' for mp3 and '720' for mp4.",
                },
            },
            "required": ["url"],
        }

    @staticmethod
    def _parse_filename_from_header(content_disposition: str, fallback_ext: str = "mp3") -> str:
        """Extract filename from HTTP Content-Disposition header."""
        if content_disposition:
            # Check filename*=utf-8''...
            match_utf8 = re.search(r"filename\*\=utf-8''([^;\r\n]+)", content_disposition, re.IGNORECASE)
            if match_utf8:
                return urllib.parse.unquote(match_utf8.group(1))

            match_std = re.search(r'filename=["\']?([^";\r\n]+)["\']?', content_disposition, re.IGNORECASE)
            if match_std:
                return match_std.group(1).strip()

        return f"youtube_media.{fallback_ext}"

    async def execute(self, **kwargs: Any) -> str:
        self.last_generated_files = []
        url = kwargs.get("url", "").strip()
        media_format = (kwargs.get("format") or "mp3").lower().strip()
        if media_format not in ("mp3", "mp4"):
            media_format = "mp3"

        default_quality = "320" if media_format == "mp3" else "720"
        quality = kwargs.get("quality") or default_quality
        guild_id = kwargs.get("guild_id", 0)
        progress_reporter: Optional[DiscordProgressReporter] = kwargs.get("progress_reporter")

        if not url:
            return "Error: YouTube URL is required to download media."

        if progress_reporter:
            await progress_reporter.update(f"⏳ 正在連線 AudioMIDI Studio 下載 YouTube {media_format.upper()}...", 10.0, force=True)

        download_endpoint = f"{self.api_url}/api/youtube/download"
        params = {
            "url": url,
            "format": media_format,
            "quality": str(quality),
        }

        req_timeout = aiohttp.ClientTimeout(total=self.timeout)

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(download_endpoint, params=params, timeout=req_timeout) as resp:
                    if resp.status != 200:
                        err_text = await resp.text()
                        return f"Error: AudioMIDI Studio returned status {resp.status}: {err_text}"

                    cd_header = resp.headers.get("Content-Disposition", "")
                    filename = self._parse_filename_from_header(cd_header, fallback_ext=media_format)
                    file_bytes = await resp.read()

            if not file_bytes:
                return "Error: Downloaded file is empty."

            # Check and compress if file size exceeds Discord limit (25 MB)
            final_bytes, was_compressed, compress_info = await MediaCompressor.compress_media(
                file_bytes=file_bytes,
                filename=filename,
                target_max_bytes=MAX_DISCORD_FILE_BYTES,
                progress_reporter=progress_reporter,
            )

            final_size_mb = len(final_bytes) / (1024 * 1024)
            if len(final_bytes) <= MAX_DISCORD_FILE_BYTES:
                self.last_generated_files = [(filename, final_bytes)]
                if was_compressed:
                    size_line = f"- **檔案大小**：{final_size_mb:.2f} MB ({compress_info})\n"
                else:
                    size_line = f"- **檔案大小**：{final_size_mb:.2f} MB\n"
                status_footer = "✅ **檔案已隨附於訊息中提供下載！**"
            else:
                self.last_generated_files = []
                size_line = f"- **檔案大小**：{final_size_mb:.2f} MB\n"
                status_footer = (
                    f"⚠️ **檔案過大**：此媒體即便經過壓縮仍達 {final_size_mb:.1f} MB，"
                    f"超過 Discord 25 MB 上傳上限，無法作為附件直接上傳。請前往原網址觀看：<{url}>"
                )

            report = (
                f"### 📥 YouTube 媒體下載完成：`{filename}`\n"
                f"- **格式**：{media_format.upper()}\n"
                f"- **品質**：{quality}\n"
                f"{size_line}"
                f"- **來源**：{url}\n\n"
                f"{status_footer}"
            )

            repo = kwargs.get("artifact_repository") or self.artifact_repository
            if repo and guild_id:
                repo.save(guild_id, self.name, {"url": url, "format": media_format, "quality": quality}, report)

            if progress_reporter:
                if self.last_generated_files:
                    await progress_reporter.finish(f"✅ 下載與處理完成！正在上傳 {filename}...")
                else:
                    await progress_reporter.finish(f"⚠️ 媒體下載完成，但因超過 Discord 上限無法附加。")

            return report

        except Exception as exc:
            logger.exception("Failed to download YouTube media: %s", exc)
            if progress_reporter:
                await progress_reporter.update(f"⚠️ 下載過程發生錯誤: `{exc}`", force=True)
            return f"Error downloading YouTube media: {exc}"

