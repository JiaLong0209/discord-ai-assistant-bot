from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List

try:
    from ddgs import DDGS
except ImportError:
    from duckduckgo_search import DDGS  # type: ignore

from .base import BaseTool

logger = logging.getLogger(__name__)


class WebSearchTool(BaseTool):
    """Tool for searching the web via DuckDuckGo without API keys."""

    def __init__(self, default_max_results: int = 5) -> None:
        self.default_max_results = default_max_results

    @property
    def name(self) -> str:
        return "web_search"

    @property
    def description(self) -> str:
        return (
            "Search the web for up-to-date information, current news, facts, documentation, "
            "or general knowledge. Use this when the user asks questions about recent events, "
            "specific technical facts, weather, stocks, or things requiring live search."
        )

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "The search keywords or query string. Use descriptive topic keywords and "
                        "avoid overly rigid date constraints unless specifically requested."
                    ),
                },
                "max_results": {
                    "type": "integer",
                    "description": "Maximum number of search results to retrieve (1 to 10, default is 5).",
                },
            },
            "required": ["query"],
        }

    def _sync_search(self, query: str, max_results: int) -> List[Dict[str, str]]:
        """Synchronous DuckDuckGo search execution with news and clean query fallbacks."""
        results: List[Dict[str, str]] = []

        def _parse_items(raw_items: List[dict]) -> None:
            for item in raw_items:
                results.append({
                    "title": (item.get("title") or "").strip(),
                    "url": (item.get("url") or item.get("href") or "").strip(),
                    "snippet": (item.get("body") or item.get("snippet") or "").strip(),
                })

        try:
            with DDGS() as ddgs:
                # 1. Try standard web text search
                try:
                    raw = list(ddgs.text(query, max_results=max_results))
                    _parse_items(raw)
                except Exception as text_exc:
                    logger.debug("ddgs.text returned no results or exception: %s", text_exc)

                # 2. If no text results, attempt news search
                if not results:
                    try:
                        raw = list(ddgs.news(query, max_results=max_results))
                        _parse_items(raw)
                    except Exception as news_exc:
                        logger.debug("ddgs.news returned no results or exception: %s", news_exc)
        except Exception as exc:
            logger.error("DuckDuckGo search error for query '%s': %s", query, exc)

        logger.info("WebSearchTool fetched %d result(s) for query '%s'", len(results), query)
        return results

    async def execute(self, query: str, max_results: int = 5, **kwargs: Any) -> str:
        """Execute DuckDuckGo search asynchronously and return formatted markdown."""
        query = (query or "").strip()
        if not query:
            return "Error: Empty search query provided."

        progress_reporter = kwargs.get("progress_reporter")
        if progress_reporter:
            try:
                await progress_reporter.update(f"🔍 **[Web Search]** 正在透過 DuckDuckGo 檢索即時資料：`{query}`...", percent=40.0)
            except Exception:
                pass

        num_results = max(1, min(max_results or self.default_max_results, 10))
        logger.info("Executing WebSearchTool for query: '%s' (limit: %d)", query, num_results)

        results = await asyncio.to_thread(self._sync_search, query, num_results)
        if not results:
            if progress_reporter:
                try:
                    await progress_reporter.finish(f"⚠️ **[Web Search]** 未檢索到相關結果：`{query}`")
                except Exception:
                    pass
            return f"No search results found for query: '{query}'."

        if progress_reporter:
            try:
                await progress_reporter.finish(f"✅ **[Web Search]** 檢索完成，共取得 {len(results)} 筆即時資料！")
            except Exception:
                pass

        formatted_lines = [f"### Web Search Results for: `{query}`\n"]
        for idx, item in enumerate(results, start=1):
            title = item.get("title") or "Untitled"
            url = item.get("url") or item.get("href") or ""
            snippet = item.get("snippet") or item.get("body") or "No snippet available."
            formatted_lines.append(f"{idx}. **[{title}]({url})**\n   {snippet}\n")

        return "\n".join(formatted_lines)
