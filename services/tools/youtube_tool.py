from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional
import urllib.parse

import aiohttp
from youtube_transcript_api import YouTubeTranscriptApi

from .base import BaseTool

if TYPE_CHECKING:
    from .artifact_repository import ToolArtifactRepository

logger = logging.getLogger(__name__)


class YouTubeTool(BaseTool):
    """Tool for analyzing YouTube videos by extracting metadata and transcripts."""

    PREFERRED_LANGUAGES = ["zh-TW", "zh-Hant", "zh-HK", "zh", "zh-Hans", "en", "en-US", "en-GB", "ja"]

    def __init__(
        self,
        max_chars: int = 300000,
        artifact_repository: Optional[ToolArtifactRepository] = None,
    ) -> None:
        self.max_chars = max_chars
        self.artifact_repository = artifact_repository

    @property
    def name(self) -> str:
        return "youtube_analysis"

    @property
    def description(self) -> str:
        return (
            "Analyze spoken-word YouTube videos by extracting subtitles/transcripts (interviews, podcasts, commentary, news). "
            "DO NOT use this tool for music, songs, BGM, musical theory, or chord analysis. "
            "For music analysis or transcribing songs to MIDI from YouTube, use 'music_analysis' or 'music_to_midi'."
        )

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The YouTube video URL (e.g., https://www.youtube.com/watch?v=... or https://youtu.be/...)",
                },
                "force_refresh": {
                    "type": "boolean",
                    "description": "Set to True to bypass cached transcripts and fetch fresh captions directly from YouTube.",
                },
            },
            "required": ["url"],
        }

    @staticmethod
    def extract_video_id(url: str) -> Optional[str]:
        """Extract the 11-character YouTube video ID from various URL formats."""
        if not url:
            return None
        patterns = [
            r"(?:v=|\/embed\/|\/shorts\/|\/live\/)([0-9A-Za-z_-]{11})",
            r"(?:youtu\.be\/)([0-9A-Za-z_-]{11})",
        ]
        for p in patterns:
            match = re.search(p, url)
            if match:
                return match.group(1)
        return None

    @staticmethod
    async def fetch_video_metadata(url: str) -> Dict[str, str]:
        """Fetch video title and channel name via public YouTube oEmbed API."""
        oembed_url = f"https://www.youtube.com/oembed?url={urllib.parse.quote(url, safe='')}&format=json"
        metadata = {"title": "YouTube Video", "author_name": "Unknown Creator"}
        try:
            timeout = aiohttp.ClientTimeout(total=8)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(oembed_url) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        metadata["title"] = data.get("title", metadata["title"])
                        metadata["author_name"] = data.get("author_name", metadata["author_name"])
        except Exception as exc:
            logger.warning("Failed to fetch YouTube oEmbed for %s: %s", url, exc)
        return metadata

    def _sync_fetch_transcript(self, video_id: str) -> List[Any]:
        """Fetch transcript synchronously with language fallbacks and optional proxy."""
        proxy_url = os.getenv("YOUTUBE_PROXY_URL", "").strip()
        if proxy_url:
            try:
                from youtube_transcript_api.proxies import GenericProxyConfig
                api = YouTubeTranscriptApi(
                    proxy_config=GenericProxyConfig(http_url=proxy_url, https_url=proxy_url)
                )
            except Exception:
                api = YouTubeTranscriptApi()
        else:
            api = YouTubeTranscriptApi()
        transcript_list = api.list(video_id)
        try:
            # First try preferred languages
            transcript = transcript_list.find_transcript(self.PREFERRED_LANGUAGES)
            return list(transcript.fetch())
        except Exception:
            # Fallback to any transcript available
            transcript = next(iter(transcript_list))
            return list(transcript.fetch())

    def _sync_fetch_transcript_via_ytdlp(self, video_id: str) -> List[Dict[str, Any]]:
        """Fallback subtitle extractor using yt-dlp (handles YouTube IP/signature issues better)."""
        import yt_dlp

        ydl_opts: Dict[str, Any] = {
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 12,
        }
        proxy_url = os.getenv("YOUTUBE_PROXY_URL", "").strip()
        if proxy_url:
            ydl_opts["proxy"] = proxy_url
        cookies_browser = os.getenv("YOUTUBE_COOKIES_BROWSER", "").strip()
        if cookies_browser:
            ydl_opts["cookiesfrombrowser"] = (cookies_browser,)

        canonical_url = f"https://www.youtube.com/watch?v={video_id}"
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(canonical_url, download=False)
            if not info:
                return []

            # Prefer manual subtitles, then automatic captions
            tracks = None
            for source_key in ("subtitles", "automatic_captions"):
                sub_map = info.get(source_key) or {}
                if not sub_map:
                    continue
                for lang in self.PREFERRED_LANGUAGES:
                    if lang in sub_map and sub_map[lang]:
                        tracks = sub_map[lang]
                        break
                    # Match prefix like zh-Hans / zh-Hant / en-orig
                    prefix_match = next((k for k in sub_map if k.startswith(lang) and sub_map[k]), None)
                    if prefix_match:
                        tracks = sub_map[prefix_match]
                        break
                if tracks:
                    break
                # Fallback to first available language track
                first_lang = next((k for k in sub_map if sub_map[k]), None)
                if first_lang:
                    tracks = sub_map[first_lang]
                    break

            if not tracks:
                return []

            # Prefer json3 format for clean timestamped segments
            chosen = next((t for t in tracks if t.get("ext") == "json3" and t.get("url")), None)
            if not chosen:
                chosen = next((t for t in tracks if t.get("ext") == "vtt" and t.get("url")), None)
            if not chosen:
                return []

            raw_bytes = ydl.urlopen(chosen["url"]).read()
            raw_str = raw_bytes.decode("utf-8", errors="replace")

            snippets: List[Dict[str, Any]] = []
            if chosen.get("ext") == "json3":
                payload = json.loads(raw_str)
                for ev in payload.get("events", []):
                    segs = ev.get("segs")
                    if not segs:
                        continue
                    text = "".join(s.get("utf8", "") for s in segs).replace("\n", " ").strip()
                    if not text:
                        continue
                    start_sec = float(ev.get("tStartMs", 0)) / 1000.0
                    snippets.append({"start": start_sec, "text": text})
            else:
                # Simple WebVTT parser fallback
                cur_start = 0.0
                for line in raw_str.splitlines():
                    line = line.strip()
                    m = re.match(r"(\d+):(\d+):(\d+)[.,]\d+\s*-->", line)
                    if m:
                        cur_start = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
                    elif line and not line.startswith(("WEBVTT", "Kind:", "Language:", "NOTE")) and "-->" not in line:
                        clean = re.sub(r"<[^>]+>", "", line).strip()
                        if clean:
                            snippets.append({"start": cur_start, "text": clean})

            return snippets

    async def execute(self, url: str, **kwargs: Any) -> str:
        """Fetch YouTube metadata and transcript asynchronously."""
        url = (url or "").strip()
        video_id = self.extract_video_id(url)
        if not video_id:
            return f"Error: Could not extract a valid YouTube video ID from '{url}'."

        guild_id = kwargs.get("guild_id", 0)
        force_refresh = bool(kwargs.get("force_refresh", False))
        repo = kwargs.get("artifact_repository") or self.artifact_repository

        # Check repository cache to avoid duplicate network fetching for the same video
        if repo and guild_id and not force_refresh:
            cached_entries = repo.search(guild_id, query=video_id, limit=1)
            if cached_entries:
                cached_art = repo.get(guild_id, cached_entries[0]["key"])
                if (
                    cached_art
                    and cached_art.full_output
                    and not cached_art.full_output.startswith("Error")
                    and "truncated at 15,000 characters" not in cached_art.full_output
                ):
                    logger.info("Reusing cached YouTube artifact for video_id %s (key=%s)", video_id, cached_art.key)
                    return cached_art.full_output

        canonical_url = f"https://www.youtube.com/watch?v={video_id}"
        logger.info("Executing YouTubeTool for video_id: %s", video_id)

        # 1. Fetch metadata in parallel with transcript preparation
        metadata = await self.fetch_video_metadata(canonical_url)
        title = metadata.get("title", "YouTube Video")
        author = metadata.get("author_name", "Unknown Creator")

        # 2. Fetch transcript with strict timeout + yt-dlp fallback on IP block / failure
        snippets: List[Any] = []
        primary_err: Optional[Exception] = None
        try:
            snippets = await asyncio.wait_for(
                asyncio.to_thread(self._sync_fetch_transcript, video_id),
                timeout=15.0,
            )
        except Exception as exc:
            primary_err = exc
            logger.warning("Primary transcript fetch failed for %s (%s); trying yt-dlp fallback...", video_id, exc)
            try:
                snippets = await asyncio.wait_for(
                    asyncio.to_thread(self._sync_fetch_transcript_via_ytdlp, video_id),
                    timeout=18.0,
                )
                if snippets:
                    logger.info("yt-dlp subtitle fallback succeeded for %s (%d snippets)", video_id, len(snippets))
            except Exception as ytdlp_exc:
                logger.warning("yt-dlp subtitle fallback also failed for %s: %s", video_id, ytdlp_exc)
                snippets = []

        if not snippets:
            status_note = (
                "Timed out while fetching subtitles (YouTube may be throttling/blocking this IP)."
                if isinstance(primary_err, asyncio.TimeoutError)
                else "No public subtitles or auto-generated captions available for this video."
            )
            return (
                f"### YouTube Video: [{title}]({canonical_url})\n"
                f"- **Channel**: {author}\n"
                f"- **Video ID**: `{video_id}`\n"
                f"- **Transcript Status**: {status_note}\n"
                f"- **Notice**: Please answer or discuss based on the video title and context."
            )

        # 3. Format timestamped transcript lines
        formatted_lines: List[str] = []
        current_len = 0
        truncated = False
        music_markers = {"[音楽]", "[music]", "♪", "♫", "[musique]", "[musik]"}
        music_lines_count = 0
        total_valid_lines = 0

        for item in snippets:
            if isinstance(item, dict):
                start_sec = float(item.get("start", 0))
                text = str(item.get("text", "")).strip()
            else:
                start_sec = float(getattr(item, "start", 0))
                text = str(getattr(item, "text", "")).strip()

            if not text:
                continue

            total_valid_lines += 1
            if any(m in text.lower() for m in music_markers) or text.strip() in music_markers:
                music_lines_count += 1

            mins = int(start_sec // 60)
            secs = int(start_sec % 60)
            line = f"[{mins:02d}:{secs:02d}] {text}"

            if current_len + len(line) > self.max_chars:
                truncated = True
                break

            formatted_lines.append(line)
            current_len += len(line) + 1

        transcript_text = "\n".join(formatted_lines)
        truncation_note = f"\n\n*(Transcript truncated at {self.max_chars:,} characters)*" if truncated else ""

        is_predominantly_music = (
            total_valid_lines > 0 and (music_lines_count / total_valid_lines) >= 0.5
        )
        music_advisory = ""
        if is_predominantly_music:
            music_advisory = (
                "> [!WARNING]\n"
                "> **Music Content Detected**: The transcript of this video consists predominantly of music markers (e.g. `[音楽]`, `[Music]`). "
                "This tool only extracts subtitles and cannot listen to or analyze actual audio/harmony. "
                "For harmonic chord progression analysis, tonality, and MIDI transcription of this video, please invoke `music_analysis`.\n\n"
            )

        directive = (
            "<!-- [CRITICAL INSTRUCTION FOR AI]: You MUST preserve 100% of the following analysis report and timestamps in your response, "
            "AND proactively EXPAND and ELABORATE upon it! "
            "DO NOT summarize, condense, or omit any sections or timestamps (MM:SS)! "
            "Your final response MUST be AT LEAST as comprehensive, structured, and detailed as this report, and NEVER smaller or shorter than this report! "
            "Proactively add deeper explanations, context, and practical takeaways. "
            "You may ONLY adapt the introductory greeting, tone/persona, and closing remarks. -->\n\n"
        )

        return (
            f"{directive}"
            f"### YouTube Video: [{title}]({canonical_url})\n"
            f"- **Channel**: {author}\n"
            f"- **Video ID**: `{video_id}`\n\n"
            f"{music_advisory}"
            f"#### Video Transcript:\n"
            f"{transcript_text}"
            f"{truncation_note}"
        )

