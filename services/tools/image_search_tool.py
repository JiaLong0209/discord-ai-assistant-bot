from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, Dict, List, Optional

try:
    from ddgs import DDGS
except ImportError:
    from duckduckgo_search import DDGS  # type: ignore

from .base import BaseTool

if TYPE_CHECKING:
    from .artifact_repository import ToolArtifactRepository

logger = logging.getLogger(__name__)


class ImageSearchTool(BaseTool):
    """Tool for searching the web for images, photos, artwork, and pose references via DuckDuckGo Images."""

    def __init__(
        self,
        default_max_results: int = 5,
        artifact_repository: Optional[ToolArtifactRepository] = None,
    ) -> None:
        self.default_max_results = default_max_results
        self.artifact_repository = artifact_repository

    @property
    def name(self) -> str:
        return "image_search"

    @property
    def description(self) -> str:
        return (
            "MANDATORY tool to search the web for images, photos, illustrations, character artwork, "
            "drawing pose references (refs), or visual media. You MUST call this tool whenever the user requests "
            "pictures, photos, character references, pose references, artwork, or explicitly says 'image search' "
            "or '找圖' or '圖片'. NEVER invent image URLs or respond with plain text when visual references are requested."
        )

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "Keywords describing the image to search for "
                        "(e.g., 'drawing pose reference', 'anime action poses', 'cat photos')."
                    ),
                },
                "max_results": {
                    "type": "integer",
                    "description": "Maximum number of image results to retrieve (1 to 10, default is 5).",
                },
            },
            "required": ["query"],
        }

    def _sync_search(self, query: str, max_results: int) -> List[Dict[str, str]]:
        """Synchronous DuckDuckGo image search execution."""
        results: List[Dict[str, str]] = []
        try:
            with DDGS() as ddgs:
                raw = list(ddgs.images(query, max_results=max_results))
                for item in raw:
                    image_url = (item.get("image") or "").strip()
                    if not image_url:
                        continue
                    results.append({
                        "title": (item.get("title") or "Image").strip(),
                        "image": image_url,
                        "url": (item.get("url") or "").strip(),
                        "thumbnail": (item.get("thumbnail") or "").strip(),
                    })
        except Exception as exc:
            logger.error("DuckDuckGo image search error for query '%s': %s", query, exc)

        logger.info("ImageSearchTool fetched %d image result(s) for query '%s'", len(results), query)
        return results

    async def execute(self, query: str, max_results: int = 5, **kwargs: Any) -> str:
        """Execute image search asynchronously and return formatted markdown."""
        query = (query or "").strip()
        if not query:
            return "Error: Empty search query provided."

        guild_id = kwargs.get("guild_id", 0)
        repo = kwargs.get("artifact_repository") or self.artifact_repository
        progress_reporter = kwargs.get("progress_reporter")

        # Check repository cache to avoid duplicate network fetching
        if repo and guild_id:
            cached_entries = repo.search(guild_id, query=query, limit=1)
            if cached_entries:
                cached_art = repo.get(guild_id, cached_entries[0]["key"])
                if cached_art and cached_art.full_output and cached_art.tool_name == self.name:
                    logger.info("Reusing cached image search artifact for query '%s' (key=%s)", query, cached_art.key)
                    if progress_reporter:
                        try:
                            await progress_reporter.finish("✅ **[Image Search]** 已自快取載入圖片搜尋結果！")
                        except Exception:
                            pass
                    return cached_art.full_output

        if progress_reporter:
            try:
                await progress_reporter.update(f"🖼️ **[Image Search]** 正在檢索圖片素材：`{query}`...", percent=50.0)
            except Exception:
                pass

        num_results = max(1, min(int(float(max_results or self.default_max_results)), 10))
        logger.info("Executing ImageSearchTool for query: '%s' (limit: %d)", query, num_results)

        results = await asyncio.to_thread(self._sync_search, query, num_results)
        if not results:
            if progress_reporter:
                try:
                    await progress_reporter.finish(f"⚠️ **[Image Search]** 未檢索到相關圖片：`{query}`")
                except Exception:
                    pass
            return f"No image results found for query: '{query}'."

        if progress_reporter:
            try:
                await progress_reporter.finish(f"✅ **[Image Search]** 圖片檢索完成，共取得 {len(results)} 張素材！")
            except Exception:
                pass

        formatted_lines = [f"### Image Search Results for: `{query}`\n"]
        for idx, item in enumerate(results, start=1):
            title = item.get("title") or "Image"
            img_url = item.get("image") or ""
            source_url = item.get("url") or ""
            source_line = f"   - **Source Page**: [{source_url}]({source_url})" if source_url else ""
            formatted_lines.append(
                f"{idx}. **{title}**\n"
                f"   - **Direct Image**: {img_url}\n"
                f"{source_line}\n"
            )

        return "\n".join(formatted_lines).strip()

