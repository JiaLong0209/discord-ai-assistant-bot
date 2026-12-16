from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULT_TRIGGERS: Dict[str, str] = {
    "屁眼": "🥺",
    "皮炎": "🥺",
    "ぴえん": "🥺",
}


class ReactionTriggerService:
    """Manages server-wise keyword-to-emoji reaction triggers with JSON persistence."""

    def __init__(
        self,
        base_dir: str = "storage/memory",
        guild_settings: Optional[Any] = None,
        default_enabled: bool = False,
    ) -> None:
        self.base_dir = Path(base_dir)
        self.guild_settings = guild_settings
        self.default_enabled = default_enabled
        self._cache: Dict[int, Dict[str, Any]] = {}

    def _get_config_path(self, guild_id: int) -> Path:
        guild_dir = self.base_dir / str(guild_id)
        return guild_dir / "reaction_triggers.json"

    def get_guild_config(self, guild_id: int) -> Dict[str, Any]:
        """Load guild keyword reaction triggers, falling back to defaults if not present."""
        if guild_id in self._cache:
            return self._cache[guild_id]

        path = self._get_config_path(guild_id)
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        data.setdefault("enabled", self.default_enabled)
                        data.setdefault("triggers", dict(DEFAULT_TRIGGERS))
                        self._cache[guild_id] = data
                        return data
            except Exception as exc:
                logger.warning("Failed to load reaction triggers for guild %s: %s", guild_id, exc)

        default_config = {
            "enabled": self.default_enabled,
            "triggers": dict(DEFAULT_TRIGGERS),
        }
        self._cache[guild_id] = default_config
        return default_config

    def _save_guild_config(self, guild_id: int, config: Dict[str, Any]) -> None:
        path = self._get_config_path(guild_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_suffix(".tmp")
        try:
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(config, f, ensure_ascii=False, indent=2)
            temp_path.replace(path)
            self._cache[guild_id] = config
        except Exception as exc:
            logger.error("Failed to save reaction triggers for guild %s: %s", guild_id, exc)

    def is_enabled(self, guild_id: int) -> bool:
        """Check if keyword reactions are enabled for this server.

        Precedence:
        1. Explicit `reaction_triggers_enabled` override in `settings.json` (GuildSettingsService)
        2. Existing `reaction_triggers.json` `"enabled"` field on disk (legacy compatibility)
        3. Service `default_enabled` (False by default)
        """
        if self.guild_settings is not None and self.guild_settings.has_override(guild_id, "reaction_triggers_enabled"):
            return bool(self.guild_settings.get(guild_id, "reaction_triggers_enabled", self.default_enabled))

        path = self._get_config_path(guild_id)
        if guild_id in self._cache or path.exists():
            cfg = self.get_guild_config(guild_id)
            return bool(cfg.get("enabled", self.default_enabled))

        return self.default_enabled

    def set_enabled(self, guild_id: int, enabled: bool) -> None:
        """Enable or disable keyword reactions for this server (synced with settings.json)."""
        cfg = self.get_guild_config(guild_id)
        cfg["enabled"] = enabled
        self._save_guild_config(guild_id, cfg)
        if self.guild_settings is not None:
            self.guild_settings.set(guild_id, "reaction_triggers_enabled", enabled)

    def get_triggers(self, guild_id: int) -> Dict[str, str]:
        """Return all keyword triggers for this server."""
        cfg = self.get_guild_config(guild_id)
        return dict(cfg.get("triggers", {}))

    def add_trigger(self, guild_id: int, keyword: str, emoji: str) -> None:
        """Add or update a keyword -> emoji trigger for this server."""
        clean_kw = keyword.strip()
        clean_emoji = emoji.strip()
        if not clean_kw or not clean_emoji:
            raise ValueError("Keyword and emoji must not be empty.")

        cfg = self.get_guild_config(guild_id)
        triggers = cfg.setdefault("triggers", {})
        triggers[clean_kw] = clean_emoji
        self._save_guild_config(guild_id, cfg)
        logger.info("Added reaction trigger for guild %s: '%s' -> %s", guild_id, clean_kw, clean_emoji)

    def remove_trigger(self, guild_id: int, keyword: str) -> bool:
        """Remove a keyword trigger. Returns True if removed, False if not found."""
        clean_kw = keyword.strip()
        cfg = self.get_guild_config(guild_id)
        triggers = cfg.get("triggers", {})

        target_key = None
        for k in triggers:
            if k.lower() == clean_kw.lower():
                target_key = k
                break

        if target_key:
            del triggers[target_key]
            self._save_guild_config(guild_id, cfg)
            logger.info("Removed reaction trigger for guild %s: '%s'", guild_id, target_key)
            return True
        return False

    def reset_triggers(self, guild_id: int) -> None:
        """Reset triggers back to default settings."""
        cfg = self.get_guild_config(guild_id)
        cfg["triggers"] = dict(DEFAULT_TRIGGERS)
        self._save_guild_config(guild_id, cfg)
        logger.info("Reset reaction triggers to default for guild %s", guild_id)

    def find_matching_triggers(self, guild_id: int, text: str) -> List[Tuple[str, str]]:
        """Find any matching keyword triggers in the message text.

        Returns:
            List of (keyword, emoji) pairs.
        """
        if not text or not self.is_enabled(guild_id):
            return []

        triggers = self.get_triggers(guild_id)
        matches: List[Tuple[str, str]] = []
        lowered_text = text.lower()

        for kw, emoji in triggers.items():
            if kw.lower() in lowered_text:
                matches.append((kw, emoji))

        return matches

    @staticmethod
    def resolve_auto_emoji(keyword: str, message_text: str = "") -> str:
        """Dynamically pick an emoji when configured as 'auto' or 'bot'."""
        combined = f"{keyword} {message_text}".lower()
        if any(w in combined for w in ("屁眼", "皮炎", "ぴえん", "哭", "難過", "痛", "虐", "救命", "qwq", "qq")):
            return "🥺"
        if any(w in combined for w in ("笑", "草", "w", "lol", "哈", "死")):
            return "💀"
        if any(w in combined for w in ("火", "強", "神", "厲害", "讚", "牛", "猛", "fire")):
            return "🔥"
        if any(w in combined for w in ("愛", "喜歡", "love", "心", "好")):
            return "❤️"
        return "🥺"

