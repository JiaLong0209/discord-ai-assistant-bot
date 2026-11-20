from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any, Dict, Optional
import urllib.parse

import aiohttp
from bs4 import BeautifulSoup

from .base import BaseTool

if TYPE_CHECKING:
    from .artifact_repository import ToolArtifactRepository

logger = logging.getLogger(__name__)


class FetchUrlTool(BaseTool):
    """Tool for fetching and extracting readable text content from any web URL."""

    DEFAULT_USER_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
    CRAWLER_USER_AGENT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
    SPA_DOMAINS = ("threads.net", "threads.com", "instagram.com", "twitter.com", "x.com")

    def __init__(
        self,
        max_chars: int = 8000,
        timeout_seconds: int = 15,
        artifact_repository: Optional[ToolArtifactRepository] = None,
    ) -> None:
        self.max_chars = max_chars
        self.timeout_seconds = timeout_seconds
        self.artifact_repository = artifact_repository

    @property
    def name(self) -> str:
        return "fetch_url"

    @property
    def description(self) -> str:
        return (
            "Fetch and extract readable article/page content from a given web URL. "
            "Use this when the user provides a link or URL and wants an article summary, "
            "documentation reading, or page analysis."
        )

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The full HTTP/HTTPS URL of the webpage to fetch.",
                },
            },
            "required": ["url"],
        }

    @staticmethod
    def _clean_html(html: str) -> tuple[str, str]:
        """Strip non-content elements and extract title and body text."""
        soup = BeautifulSoup(html, "html.parser")

        # 1. Extract metadata (OpenGraph & Twitter tags for SPAs/social sites)
        og_title = ""
        og_desc = ""
        for meta in soup.find_all("meta"):
            prop = (meta.get("property") or meta.get("name") or "").lower()
            content = (meta.get("content") or "").strip()
            if prop in ("og:title", "twitter:title") and not og_title:
                og_title = content
            elif prop in ("og:description", "twitter:description", "description") and not og_desc:
                og_desc = content

        # Page title
        title = og_title or (soup.title.string.strip() if soup.title and soup.title.string else "Untitled Page")

        # 2. Remove irrelevant and clutter tags
        for tag in soup(["script", "style", "noscript", "svg", "header", "footer", "nav", "aside", "form"]):
            tag.decompose()

        # 3. Extract text from paragraphs, headers, and article/main body
        body = soup.find("article") or soup.find("main") or soup.find("body") or soup
        body_text = body.get_text(separator="\n", strip=True) if body else ""

        # 4. Integrate OpenGraph / meta description for client-rendered SPA skeletons
        if len(body_text) < 50 and og_desc:
            text = og_desc
        elif og_desc and og_desc not in body_text:
            text = f"{og_desc}\n\n{body_text}"
        else:
            text = body_text

        # Collapse excessive newlines and spaces
        text = re.sub(r"\n{3,}", "\n\n", text)
        return title, text.strip()

    async def execute(self, url: str, **kwargs: Any) -> str:
        """Fetch webpage HTML asynchronously and return cleaned text."""
        url = (url or "").strip()
        parsed = urllib.parse.urlparse(url)
        if not parsed.scheme or parsed.scheme not in ("http", "https"):
            return f"Error: Invalid URL scheme '{url}'. Must start with http:// or https://."

        guild_id = kwargs.get("guild_id", 0)
        repo = kwargs.get("artifact_repository") or self.artifact_repository
        progress_reporter = kwargs.get("progress_reporter")

        # Check repository cache to avoid duplicate network fetching for the same URL
        if repo and guild_id and url:
            cached_entries = repo.search(guild_id, query=url, limit=1)
            if cached_entries:
                cached_art = repo.get(guild_id, cached_entries[0]["key"])
                if cached_art and cached_art.full_output:
                    logger.info("Reusing cached FetchUrl artifact for URL %s (key=%s)", url, cached_art.key)
                    if progress_reporter:
                        try:
                            await progress_reporter.finish("✅ **[Web Browse]** 已自快取載入網頁內容！")
                        except Exception:
                            pass
                    return cached_art.full_output

        if progress_reporter:
            try:
                await progress_reporter.update(f"🌐 **[Web Browse]** 正在抓取並解析網頁：{url}...", percent=40.0)
            except Exception:
                pass

        logger.info("Executing FetchUrlTool for: %s", url)
        # Select crawler UA for client-rendered social media sites, Chrome UA for general web
        hostname = (parsed.hostname or "").lower()
        if any(hostname.endswith(d) or d in hostname for d in self.SPA_DOMAINS):
            user_agent = self.CRAWLER_USER_AGENT
        else:
            user_agent = self.DEFAULT_USER_AGENT

        headers = {"User-Agent": user_agent}
        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(url, headers=headers, allow_redirects=True) as resp:
                    if resp.status != 200:
                        return f"Error fetching URL {url}: HTTP status {resp.status} ({resp.reason})"

                    content_type = resp.headers.get("Content-Type", "").lower()
                    if "text/html" not in content_type and "text/plain" not in content_type:
                        return f"Notice: URL returned non-HTML content type '{content_type}'."

                    html = await resp.text(errors="replace")
                    title, text = self._clean_html(html)

                    if not text:
                        return f"Notice: Successfully reached {url} ('{title}'), but no readable text was extracted."

                    truncated_notice = ""
                    if len(text) > self.max_chars:
                        text = text[: self.max_chars]
                        truncated_notice = f"\n\n*(Content truncated to {self.max_chars:,} characters)*"

                    if progress_reporter:
                        try:
                            await progress_reporter.finish("✅ **[Web Browse]** 網頁內容解析完成！")
                        except Exception:
                            pass

                    return (
                        f"### Webpage Content: [{title}]({url})\n"
                        f"- **URL**: {url}\n\n"
                        f"{text}"
                        f"{truncated_notice}"
                    )

        except asyncio.TimeoutError:
            logger.warning("FetchUrlTool timed out for %s", url)
            return f"Error: Request timed out while trying to reach {url}."
        except Exception as exc:
            logger.error("FetchUrlTool failed for %s: %s", url, exc)
            return f"Error reading {url}: {exc}"

