from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from .base import BaseTool
from .artifact_repository import ToolArtifactRepository

logger = logging.getLogger(__name__)


class RecallTool(BaseTool):
    """Tool for recalling and querying historical tool execution results stored for the server."""

    def __init__(self, artifact_repository: ToolArtifactRepository) -> None:
        self.artifact_repository = artifact_repository

    @property
    def name(self) -> str:
        return "recall_tool_result"

    @property
    def description(self) -> str:
        return (
            "Search or retrieve past tool execution results (web searches, browsed webpages, YouTube transcripts) "
            "stored for this server. Use 'query' to search past topics or keywords (e.g. '台積電', '沈伯洋', 'threads.com') "
            "across all historical records (even 10+ records ago), or use 'key' to retrieve a specific record. "
            "If neither is provided, returns recent runs."
        )

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Keywords or topic to search across all past tool runs for this server.",
                },
                "key": {
                    "type": "string",
                    "description": "Exact artifact key (e.g. '20261113_235805_web_search_puma_shen') if known.",
                },
            },
        }

    async def execute(
        self,
        query: Optional[str] = None,
        key: Optional[str] = None,
        guild_id: int = 0,
        **kwargs: Any
    ) -> str:
        """Execute artifact lookup or keyword search."""
        # 1. Direct Key Lookup
        if key and key.strip():
            k = key.strip()
            artifact = self.artifact_repository.get(guild_id, k)
            if not artifact:
                return f"No tool artifact found for key '{k}'. You can search by keywords using the 'query' parameter."

            return (
                f"### Historical Tool Artifact: `{artifact.key}`\n"
                f"- **Tool**: `{artifact.tool_name}`\n"
                f"- **Executed At**: {artifact.timestamp}\n"
                f"- **Summary**: {artifact.summary}\n\n"
                f"#### Full Cached Result:\n"
                f"{artifact.full_output}"
            )

        # 2. Keyword Search
        if query and query.strip():
            q = query.strip()
            matches = self.artifact_repository.search(guild_id, q, limit=5)
            if not matches:
                return f"No past tool records found matching query '{q}' in this server."

            # If single exact match, load its full artifact content for convenience
            if len(matches) == 1:
                single_key = matches[0].get("key", "")
                artifact = self.artifact_repository.get(guild_id, single_key)
                if artifact:
                    return (
                        f"### Historical Tool Artifact Match: `{artifact.key}`\n"
                        f"- **Tool**: `{artifact.tool_name}`\n"
                        f"- **Executed At**: {artifact.timestamp}\n"
                        f"- **Summary**: {artifact.summary}\n\n"
                        f"#### Full Cached Result:\n"
                        f"{artifact.full_output}"
                    )

            # Multiple matches: return structured list with keys
            lines = [f"Found {len(matches)} historical tool execution(s) matching '{q}':"]
            for m in matches:
                lines.append(
                    f"- **`{m.get('key')}`** ({m.get('timestamp')}) | `{m.get('tool')}`: {m.get('summary')}"
                )
            lines.append("\nTo load full content of any of these, call `recall_tool_result(key='<key>')`.")
            return "\n".join(lines)

        # 3. List Recent
        recent = self.artifact_repository.list_recent(guild_id, limit=5)
        if not recent:
            return "No tool execution artifacts have been recorded for this server yet."

        lines = ["Recent tool executions for this server:"]
        for r in recent:
            lines.append(
                f"- **`{r.get('key')}`** ({r.get('timestamp')}) | `{r.get('tool')}`: {r.get('summary')}"
            )
        lines.append("\nTo retrieve full content, call `recall_tool_result(key='<key>')`.")
        return "\n".join(lines)

