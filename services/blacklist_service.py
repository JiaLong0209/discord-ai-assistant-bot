from __future__ import annotations

from datetime import datetime
import json
import logging
import os
import threading
from typing import Any, Dict, List, Optional, Union

logger = logging.getLogger(__name__)


class BlacklistService:
    """Service managing per-guild blacklists for ignoring users/bots in chat history and memory."""

    def __init__(self, storage_dir: str = "storage/memory") -> None:
        self.storage_dir = storage_dir
        self._cache: Dict[int, List[Dict[str, Any]]] = {}
        self._lock = threading.Lock()
        os.makedirs(self.storage_dir, exist_ok=True)

    def _get_blacklist_file(self, guild_id: int) -> str:
        folder = str(guild_id) if guild_id else "dm"
        dir_path = os.path.join(self.storage_dir, folder)
        os.makedirs(dir_path, exist_ok=True)
        return os.path.join(dir_path, "blacklist.json")

    def _load(self, guild_id: int) -> List[Dict[str, Any]]:
        file_path = self._get_blacklist_file(guild_id)
        if not os.path.exists(file_path):
            return []
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
        except Exception as exc:
            logger.warning("Failed to load blacklist for guild %s: %s", guild_id, exc)
        return []

    def _save(self, guild_id: int, entries: List[Dict[str, Any]]) -> None:
        file_path = self._get_blacklist_file(guild_id)
        try:
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(entries, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.error("Failed to save blacklist for guild %s: %s", guild_id, exc)

    def get_entries(self, guild_id: int) -> List[Dict[str, Any]]:
        """Return a copy of all blacklist entries for the specified guild."""
        with self._lock:
            if guild_id not in self._cache:
                self._cache[guild_id] = self._load(guild_id)
            return list(self._cache[guild_id])

    def is_blacklisted(
        self,
        guild_id: int,
        user_id: Optional[int] = None,
        user_name: Optional[str] = None,
        display_name: Optional[str] = None
    ) -> bool:
        """Check if a user/bot is blacklisted by numeric ID or username substring (case-insensitive)."""
        entries = self.get_entries(guild_id)
        if not entries:
            return False

        u_names = [s.strip().lower() for s in (user_name, display_name) if s]

        for item in entries:
            # Check matching by numeric ID
            item_id = item.get("id")
            if item_id is not None and user_id is not None and int(item_id) == int(user_id):
                return True

            # Check matching by name keyword (case-insensitive substring)
            kw = (item.get("name") or "").strip().lower()
            if kw and any(kw in uname for uname in u_names):
                return True

        return False

    def add(
        self,
        guild_id: int,
        target: Union[int, str],
        name: Optional[str] = None
    ) -> Dict[str, Any]:
        """Add an ID or name keyword to the guild's blacklist.

        Args:
            guild_id: The Discord guild ID.
            target: Discord user ID (int or numeric str) or a name keyword (str).
            name: Optional display name for clarity when target is an ID.

        Returns:
            The created or existing entry dictionary.
        """
        with self._lock:
            if guild_id not in self._cache:
                self._cache[guild_id] = self._load(guild_id)

            entries = self._cache[guild_id]
            now_str = datetime.now().strftime("%Y/%m/%d %H:%M:%S")

            # Determine whether target is ID or string
            parsed_id: Optional[int] = None
            raw_str = str(target).strip()
            if raw_str.isdigit():
                parsed_id = int(raw_str)
                entry_name = (name or raw_str).strip()
            else:
                entry_name = raw_str

            # Check if already exists
            for existing in entries:
                if parsed_id is not None and existing.get("id") == parsed_id:
                    if name:
                        existing["name"] = name
                    self._save(guild_id, entries)
                    return existing
                if parsed_id is None and existing.get("name", "").strip().lower() == entry_name.lower():
                    return existing

            new_entry: Dict[str, Any] = {
                "id": parsed_id,
                "name": entry_name,
                "added_at": now_str
            }
            entries.append(new_entry)
            self._save(guild_id, entries)
            logger.info("Added %s to blacklist for guild %s", new_entry, guild_id)
            return new_entry

    def remove(self, guild_id: int, target: Union[int, str]) -> bool:
        """Remove an entry from the blacklist by ID or name string."""
        with self._lock:
            if guild_id not in self._cache:
                self._cache[guild_id] = self._load(guild_id)

            entries = self._cache[guild_id]
            target_str = str(target).strip().lower()
            orig_len = len(entries)

            self._cache[guild_id] = [
                e for e in entries
                if str(e.get("id") or "").lower() != target_str
                and (e.get("name") or "").strip().lower() != target_str
            ]

            removed = len(self._cache[guild_id]) < orig_len
            if removed:
                self._save(guild_id, self._cache[guild_id])
                logger.info("Removed '%s' from blacklist for guild %s", target, guild_id)
            return removed

    def clear(self, guild_id: int) -> int:
        """Clear all blacklist entries for the specified guild."""
        with self._lock:
            if guild_id not in self._cache:
                self._cache[guild_id] = self._load(guild_id)

            count = len(self._cache[guild_id])
            self._cache[guild_id] = []
            self._save(guild_id, [])
            logger.info("Cleared %d blacklist entries for guild %s", count, guild_id)
            return count

