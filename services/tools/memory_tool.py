from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from services.memory_service import MemoryService
from .base import BaseTool

logger = logging.getLogger(__name__)


class MemoryTool(BaseTool):
    """Tool allowing AI to autonomously store or inspect server persistent memory."""

    def __init__(self, memory_service: MemoryService) -> None:
        self.memory_service = memory_service

    @property
    def name(self) -> str:
        return "server_memory"

    @property
    def description(self) -> str:
        return (
            "Read or update the server's long-term memory (memory.md). "
            "Use this when the user asks to remember a personal detail, preference, server rule, "
            "or when the user explicitly instructs: '記住...', '記下來...', 'remember that...'. "
            "Actions: 'add_fact' to save a new note/fact, or 'view_memory' to read current memory."
        )

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["add_fact", "view_memory"],
                    "description": "The memory action: 'add_fact' to record a new note, or 'view_memory' to read current memory.",
                },
                "note": {
                    "type": "string",
                    "description": "The fact or note to remember (required when action is 'add_fact').",
                },
                "guild_id": {
                    "type": "integer",
                    "description": "The Discord server guild ID (optional, auto-injected if known).",
                },
                "guild_name": {
                    "type": "string",
                    "description": "The Discord server name (optional, auto-injected if known).",
                },
            },
            "required": ["action"],
        }

    async def execute(
        self,
        action: str,
        note: str = "",
        guild_id: int = 0,
        guild_name: str = "",
        **kwargs: Any
    ) -> str:
        action = (action or "").strip().lower()
        logger.info("Executing MemoryTool action='%s' for guild %s", action, guild_id)

        if action == "add_fact":
            clean_note = (note or "").strip()
            if not clean_note:
                return "Error: Note content cannot be empty when adding a memory fact."
            self.memory_service.add_custom_memory(guild_id, clean_note, guild_name)
            return f"Success: Recorded new fact to server memory: '{clean_note}'"

        elif action == "view_memory":
            content = self.memory_service.get_memory(guild_id, guild_name)
            return f"### Current Server Memory ({guild_name or guild_id}):\n\n{content}"

        return f"Error: Unknown action '{action}'. Valid actions are 'add_fact' or 'view_memory'."

