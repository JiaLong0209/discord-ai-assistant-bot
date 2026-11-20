from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional
import urllib.parse

import aiohttp
from bs4 import BeautifulSoup

from .base import BaseTool

if TYPE_CHECKING:
    from .artifact_repository import ToolArtifactRepository

logger = logging.getLogger(__name__)


class ImageCrawlTool(BaseTool):
    """Tool for crawling and extracting direct image links from a given webpage URL."""

    DEFAULT_USER_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )

    IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".gif")
    NOISE_KEYWORDS = ("icon", "logo", "avatar", "badge", "pixel", "1x1", "tracking", "spinner", "emoji", "advert")
    GENERIC_THUMBNAILS = ("facebook_share", "share_image", "favicon", "logo_transparent", "default_avatar", "1x1", "placeholder")

    def __init__(
        self,
        default_max_images: int = 8,
        timeout_seconds: int = 15,
        artifact_repository: Optional[ToolArtifactRepository] = None,
        image_search_tool: Optional[Any] = None,
    ) -> None:
        self.default_max_images = default_max_images
        self.timeout_seconds = timeout_seconds
        self.artifact_repository = artifact_repository
        self.image_search_tool = image_search_tool

    def _get_image_search_tool(self) -> Any:
        if self.image_search_tool is None:
            from .image_search_tool import ImageSearchTool
            self.image_search_tool = ImageSearchTool(artifact_repository=self.artifact_repository)
        return self.image_search_tool

    @property
    def name(self) -> str:
        return "crawl_images"

    @property
    def description(self) -> str:
        return (
            "Crawl and extract direct image URLs from a specific webpage URL. "
            "Use this when the user provides a link or asks to crawl, extract, or find all images/illustrations "
            "from a specific webpage."
        )

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The full HTTP/HTTPS URL of the webpage to crawl images from.",
                },
                "max_images": {
                    "type": "integer",
                    "description": "Maximum number of image URLs to extract (1 to 15, default is 8).",
                },
            },
            "required": ["url"],
        }

    def _extract_images_from_html(self, base_url: str, html: str, max_images: int) -> tuple[str, List[Dict[str, str]]]:
        """Parse HTML to extract page title and relevant image URLs."""
        soup = BeautifulSoup(html, "html.parser")
        title_tag = soup.find("title")
        title = title_tag.get_text(strip=True) if title_tag else "Webpage"

        found_urls: set[str] = set()
        images: List[Dict[str, str]] = []

        def _add_image(img_url: str, alt_text: str = "") -> None:
            full_url = urllib.parse.urljoin(base_url, img_url.strip())
            parsed = urllib.parse.urlparse(full_url)
            if not parsed.scheme or parsed.scheme not in ("http", "https"):
                return
            if full_url in found_urls:
                return

            lowered = full_url.lower()
            # Filter obvious tracking or non-image assets
            if any(noise in lowered for noise in self.NOISE_KEYWORDS):
                return
            # Filter generic share thumbnails and placeholders
            if any(thumb in lowered for thumb in self.GENERIC_THUMBNAILS):
                return
            # Must look like an image or come from og:image
            if not any(ext in lowered for ext in self.IMAGE_EXTENSIONS) and "image" not in lowered:
                return

            found_urls.add(full_url)
            images.append({
                "url": full_url,
                "alt": alt_text.strip() or "Image"
            })

        # 1. OpenGraph / Twitter meta image tags
        for prop in ("og:image", "og:image:url", "twitter:image"):
            meta = soup.find("meta", property=prop) or soup.find("meta", attrs={"name": prop})
            if meta and meta.get("content"):
                _add_image(meta["content"], "Social Preview Image")

        # 2. Extract standard <img> tags
        max_imgs_int = int(max_images)
        for img in soup.find_all("img"):
            if len(images) >= max_imgs_int:
                break
            src = img.get("src") or img.get("data-src") or img.get("data-original") or img.get("data-lazy-src")
            if not src or src.startswith("data:"):
                continue
            alt = img.get("alt", "").strip()
            _add_image(src, alt)

        return title, images[:max_imgs_int]

    @staticmethod
    def _extract_search_query(url: str, parsed: urllib.parse.ParseResult, title: str) -> Optional[str]:
        """Extract a usable keyword search query from a dynamic search/gallery URL or title."""
        if parsed.query:
            qs = urllib.parse.parse_qs(parsed.query)
            for param in ("q", "query", "k", "search_query", "wd", "p", "keyword"):
                if param in qs and qs[param] and qs[param][0].strip():
                    return urllib.parse.unquote_plus(qs[param][0].strip())

        path = parsed.path.strip("/")
        if "search" in path:
            parts = [p for p in path.split("/") if p and p not in ("search", "pins", "images")]
            if parts:
                candidate = urllib.parse.unquote_plus(parts[-1]).replace("-", " ").replace("_", " ").strip()
                if candidate and len(candidate) > 2:
                    return candidate

        clean_title = re.sub(
            r"(?i)\s*[-|–]\s*(?:pinterest|google|bing|yahoo|reddit|twitter|x|wallhaven|artstation).*$",
            "",
            title
        ).strip()
        if clean_title and len(clean_title) > 3 and clean_title.lower() not in ("home", "index", "welcome", "404", "search"):
            return clean_title

        return None

    async def execute(self, url: str, max_images: int = 8, **kwargs: Any) -> str:
        """Crawl images from URL asynchronously and return markdown."""
        url = (url or "").strip()
        parsed = urllib.parse.urlparse(url)
        if not parsed.scheme or parsed.scheme not in ("http", "https"):
            return f"Error: Invalid URL scheme '{url}'. Must start with http:// or https://."

        # Check if the URL is already a direct image link
        clean_path = parsed.path.lower()
        if any(clean_path.endswith(ext) for ext in self.IMAGE_EXTENSIONS):
            logger.info("URL is already a direct image: %s", url)
            return (
                f"### Direct Image: {url}\n"
                f"1. **Direct Image**: {url}\n"
            )

        guild_id = kwargs.get("guild_id", 0)
        repo = kwargs.get("artifact_repository") or self.artifact_repository
        progress_reporter = kwargs.get("progress_reporter")

        # Check repository cache to avoid re-crawling identical page
        if repo and guild_id and url:
            cached_entries = repo.search(guild_id, query=url, limit=1)
            if cached_entries:
                cached_art = repo.get(guild_id, cached_entries[0]["key"])
                if cached_art and cached_art.full_output and cached_art.tool_name == self.name:
                    logger.info("Reusing cached image crawl artifact for url '%s' (key=%s)", url, cached_art.key)
                    if progress_reporter:
                        try:
                            await progress_reporter.finish("✅ **[Image Crawl]** 已自快取載入爬取結果！")
                        except Exception:
                            pass
                    return cached_art.full_output

        if progress_reporter:
            try:
                await progress_reporter.update(f"🕷️ **[Image Crawl]** 正在連線爬取網頁圖片：{url}...", percent=40.0)
            except Exception:
                pass

        num_images = max(1, min(int(float(max_images or self.default_max_images)), 15))
        logger.info("Executing ImageCrawlTool for URL: %s (limit: %d)", url, num_images)

        headers = {"User-Agent": self.DEFAULT_USER_AGENT}
        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(url, headers=headers, allow_redirects=True) as resp:
                    if resp.status != 200:
                        return f"Error fetching URL {url}: HTTP status {resp.status} ({resp.reason})"

                    content_type = resp.headers.get("Content-Type", "").lower()
                    if content_type.startswith("image/"):
                        logger.info("URL returned image Content-Type (%s): %s", content_type, url)
                        return (
                            f"### Direct Image: {url}\n"
                            f"1. **Direct Image**: {url}\n"
                        )

                    html = await resp.text(errors="replace")
        except asyncio.TimeoutError:
            logger.warning("ImageCrawlTool timed out for %s", url)
            return f"Error: Request timed out while trying to reach {url}."
        except Exception as exc:
            logger.error("ImageCrawlTool failed for %s: %s", url, exc)
            return f"Error crawling images from {url}: {exc}"

        title, images = self._extract_images_from_html(url, html, num_images)

        # Fallback to image search if dynamic SPA or search page yielded fewer than 2 images
        if len(images) < 2:
            query = self._extract_search_query(url, parsed, title)
            if query:
                logger.info(
                    "Image crawl yielded only %d images for %s. Triggering ImageSearchTool fallback for query '%s'",
                    len(images), url, query
                )
                search_tool = self._get_image_search_tool()
                if search_tool:
                    search_res = await search_tool.execute(query=query, max_results=num_images, **kwargs)
                    return (
                        f"### Crawled Images from: {url}\n"
                        f"*(Webpage rendered via dynamic JavaScript; Search Fallback performed for `{query}`)*\n\n"
                        f"{search_res}"
                    )

        if not images:
            if progress_reporter:
                try:
                    await progress_reporter.finish("⚠️ **[Image Crawl]** 網頁中未發現直接圖片素材")
                except Exception:
                    pass
            return f"No direct image files found on webpage: [{title}]({url})."

        if progress_reporter:
            try:
                await progress_reporter.finish(f"✅ **[Image Crawl]** 爬取完成，共提取 {len(images)} 張圖片！")
            except Exception:
                pass

        formatted_lines = [
            f"### Crawled Images: {title}\n"
            f"- **Source Webpage**: {url}\n"
            f"- **Images Found**: {len(images)}\n"
        ]
        for idx, item in enumerate(images, start=1):
            formatted_lines.append(
                f"{idx}. **{item['alt']}**\n"
                f"   - **Direct Image**: {item['url']}\n"
            )

        return "\n".join(formatted_lines).strip()

