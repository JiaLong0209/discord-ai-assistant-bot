from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import json
import logging
import os
from typing import DefaultDict, List

logger = logging.getLogger(__name__)


class ChatHistoryManager:
    """Manages rolling per-server conversational history with disk persistence across bot restarts."""

    def __init__(self, latest_n: int = 30, storage_dir: str = "storage/memory") -> None:
        self.latest_n = latest_n
        self.storage_dir = storage_dir
        self._history: DefaultDict[int, List[dict]] = defaultdict(list)
        os.makedirs(self.storage_dir, exist_ok=True)

    def _current_time(self) -> str:
        return datetime.now().strftime("%Y/%m/%d %H:%M:%S")

    def _get_history_file(self, guild_id: int) -> str:
        folder = str(guild_id) if guild_id else "dm"
        dir_path = os.path.join(self.storage_dir, folder)
        os.makedirs(dir_path, exist_ok=True)
        return os.path.join(dir_path, "temp_history.json")

    def _load_history(self, guild_id: int) -> List[dict]:
        file_path = self._get_history_file(guild_id)
        if not os.path.exists(file_path):
            return []
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data[-self.latest_n * 2:]
        except Exception as exc:
            logger.warning("Failed to load temp_history for guild %s: %s", guild_id, exc)
        return []

    def _save_history(self, guild_id: int) -> None:
        file_path = self._get_history_file(guild_id)
        try:
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(self._history[guild_id], f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.warning("Failed to save temp_history for guild %s: %s", guild_id, exc)

    def add_user_message(self, guild_id: int, user_name: str, content: str) -> None:
        if guild_id not in self._history or not self._history[guild_id]:
            self._history[guild_id] = self._load_history(guild_id)

        timestamp = self._current_time()
        self._history[guild_id].append({
            "role": "user",
            "content": f"[time: {timestamp}] {user_name}: {content}"
        })
        self._trim_history(guild_id)

    def add_reaction(
        self,
        guild_id: int,
        user_name: str,
        emoji_str: str,
        target_author: str,
        message_snippet: str = "",
    ) -> None:
        """Record a user emoji reaction event into the conversation history."""
        if guild_id not in self._history or not self._history[guild_id]:
            self._history[guild_id] = self._load_history(guild_id)

        timestamp = self._current_time()
        context_str = f" to \"{message_snippet}\"" if message_snippet else ""
        content = f"[reacted {emoji_str} to {target_author}'s message{context_str}]"
        self._history[guild_id].append({
            "role": "user",
            "content": f"[time: {timestamp}] {user_name}: {content}"
        })
        self._trim_history(guild_id)

    def add_assistant_message(self, guild_id: int, bot_name: str, content: str) -> None:
        if guild_id not in self._history or not self._history[guild_id]:
            self._history[guild_id] = self._load_history(guild_id)

        timestamp = self._current_time()
        self._history[guild_id].append({
            "role": "assistant",
            "content": f"[time: {timestamp}] {content}",
        })
        self._trim_history(guild_id)

    def _trim_history(self, guild_id: int) -> None:
        max_items = self.latest_n * 2
        if len(self._history[guild_id]) > max_items:
            self._history[guild_id] = self._history[guild_id][-max_items:]
        self._save_history(guild_id)

    def get_latest_history(self, guild_id: int, limit: int | None = None) -> List[dict]:
        if guild_id not in self._history or not self._history[guild_id]:
            self._history[guild_id] = self._load_history(guild_id)
        effective_n = limit if (limit is not None and limit > 0) else self.latest_n
        latest = self._history[guild_id][-effective_n * 2:]
        logger.info(f"Latest history: {latest}")
        return latest

    def clear_history(self, guild_id: int) -> None:
        """Clear both in-memory conversation history and persisted temp_history.json on disk."""
        self._history[guild_id] = []
        file_path = self._get_history_file(guild_id)
        if os.path.exists(file_path):
            try:
                os.remove(file_path)
                logger.info("Cleared temp_history.json for guild %s", guild_id)
            except Exception as exc:
                logger.warning("Failed to remove temp_history for guild %s: %s", guild_id, exc)
