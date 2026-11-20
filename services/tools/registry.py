from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from .base import BaseTool

if TYPE_CHECKING:
    from .artifact_repository import ToolArtifactRepository

logger = logging.getLogger(__name__)


class ToolRegistry:
    """Registry pattern to manage, look up, and dispatch tools."""

    def __init__(self, artifact_repository: Optional[ToolArtifactRepository] = None) -> None:
        self._tools: Dict[str, BaseTool] = {}
        self.artifact_repository = artifact_repository

    def register(self, tool: BaseTool) -> None:
        """Register a tool instance."""
        self._tools[tool.name] = tool
        logger.info("Registered tool: %s (%s)", tool.name, tool.__class__.__name__)

    def get(self, name: str) -> Optional[BaseTool]:
        """Retrieve a registered tool by its unique name."""
        return self._tools.get(name)

    def list_tools(self) -> List[BaseTool]:
        """List all currently registered tools."""
        return list(self._tools.values())

    def get_tool_declarations(self) -> List[Dict[str, Any]]:
        """Return the function declarations formatted for Google Gemini API."""
        if not self._tools:
            return []
        return [
            {
                "function_declarations": [
                    tool.to_gemini_declaration() for tool in self._tools.values()
                ]
            }
        ]

    INTERNAL_KWARGS: Set[str] = {
        "artifact_repository",
        "progress_reporter",
        "temp_media_service",
        "ai_provider",
    }

    @staticmethod
    def _sanitize_args_for_json(val: Any) -> Any:
        """Sanitize argument values recursively so they are safely JSON-serializable."""
        if val is None or isinstance(val, (int, float, bool, str)):
            return val
        if isinstance(val, bytes):
            return f"<bytes, len={len(val)}>"
        if isinstance(val, (list, tuple, set)):
            return [ToolRegistry._sanitize_args_for_json(x) for x in val]
        if isinstance(val, dict):
            return {
                str(k): ToolRegistry._sanitize_args_for_json(v)
                for k, v in val.items()
                if k not in ToolRegistry.INTERNAL_KWARGS
            }
        return f"<{val.__class__.__name__}>"

    async def execute(self, name: str, **kwargs: Any) -> str:
        """Execute a tool by name with provided arguments and persist artifact if configured."""
        tool = self.get(name)
        if not tool:
            err = f"Error: Tool '{name}' is not registered."
            logger.warning(err)
            return err

        try:
            logger.info("Dispatching tool execution: '%s' with args %s", name, kwargs)
            guild_id = kwargs.get("guild_id", 0)
            if self.artifact_repository and "artifact_repository" not in kwargs:
                kwargs["artifact_repository"] = self.artifact_repository

            result = await tool.execute(**kwargs)

            # Automatically persist artifact for successful non-recall tool executions
            if self.artifact_repository and guild_id and name != "recall_tool_result":
                if not (isinstance(result, str) and result.startswith("Error:")):
                    try:
                        clean_args = {
                            k: self._sanitize_args_for_json(v)
                            for k, v in kwargs.items()
                            if k not in self.INTERNAL_KWARGS
                        }
                        self.artifact_repository.save(
                            guild_id=guild_id,
                            tool_name=name,
                            args=clean_args,
                            output=result
                        )
                    except Exception as repo_exc:
                        logger.warning("Failed to auto-save tool artifact for %s: %s", name, repo_exc)

            return result
        except Exception as exc:
            logger.exception("Error executing tool '%s': %s", name, exc)
            return f"Error executing tool '{name}': {exc}"

