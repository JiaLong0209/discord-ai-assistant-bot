from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

logger = logging.getLogger(__name__)

# Default per-server settings (guild settings.json stores only explicit overrides on top of these defaults)
DEFAULT_GUILD_SETTINGS: Dict[str, Any] = {
    "reaction_triggers_enabled": False,
    "emoji_mimic_enabled": False,
    "use_server_memory": True,
    "listen_all_messages": False,
    "mention_user": True,
    "backup_audio": True,
    "backup_text": True,
    "history_length": None,
    "ai_model": None,
    "ai_temperature": None,
    "system_prompt": None,
    "voicevox_speaker": None,
}


class GuildSettingsService:
    """Manages persistent per-guild settings stored at `storage/memory/<guild_id>/settings.json`.

    Only explicit per-guild overrides are written to disk; unset keys inherit global defaults
    (from `.env` / `Settings` or `DEFAULT_GUILD_SETTINGS`).
    """

    def __init__(
        self,
        base_dir: str = "storage/memory",
        defaults: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.base_dir = Path(base_dir)
        self._defaults: Dict[str, Any] = dict(DEFAULT_GUILD_SETTINGS)
        if defaults:
            self._defaults.update(defaults)
        self._cache: Dict[int, Dict[str, Any]] = {}

    @property
    def defaults(self) -> Dict[str, Any]:
        return dict(self._defaults)

    def _get_settings_path(self, guild_id: int) -> Path:
        folder = str(guild_id) if guild_id else "dm"
        guild_dir = self.base_dir / folder
        return guild_dir / "settings.json"

    def _load_overrides(self, guild_id: int) -> Dict[str, Any]:
        if guild_id in self._cache:
            return self._cache[guild_id]

        path = self._get_settings_path(guild_id)
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self._cache[guild_id] = data
                    return data
            except Exception as exc:
                logger.warning("Failed to load guild settings for %s: %s", guild_id, exc)

        self._cache[guild_id] = {}
        return self._cache[guild_id]

    def _save_overrides(self, guild_id: int, overrides: Dict[str, Any]) -> None:
        path = self._get_settings_path(guild_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_suffix(".tmp")
        try:
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(overrides, f, ensure_ascii=False, indent=2)
            temp_path.replace(path)
            self._cache[guild_id] = overrides
        except Exception as exc:
            logger.error("Failed to save guild settings for %s: %s", guild_id, exc)

    def get_overrides(self, guild_id: int) -> Dict[str, Any]:
        """Return only the explicitly overridden keys for this guild."""
        return dict(self._load_overrides(guild_id))

    def has_override(self, guild_id: int, key: str) -> bool:
        """Return True if this guild has an explicit non-missing override for `key`."""
        overrides = self._load_overrides(guild_id)
        return key in overrides and overrides[key] is not None

    def get_all(self, guild_id: int) -> Dict[str, Any]:
        """Return merged effective settings for this guild (defaults + overrides)."""
        merged = dict(self._defaults)
        overrides = self._load_overrides(guild_id)
        for k, v in overrides.items():
            if v is not None:
                merged[k] = v
        return merged

    def get(self, guild_id: int, key: str, default: Any = None) -> Any:
        """Return the effective value of `key` for this guild."""
        overrides = self._load_overrides(guild_id)
        if key in overrides and overrides[key] is not None:
            return overrides[key]
        if key in self._defaults and self._defaults[key] is not None:
            return self._defaults[key]
        return default

    def set(self, guild_id: int, key: str, value: Any) -> Dict[str, Any]:
        """Persist a single per-guild setting override (None removes the override)."""
        overrides = dict(self._load_overrides(guild_id))
        if value is None:
            overrides.pop(key, None)
        else:
            overrides[key] = value
        self._save_overrides(guild_id, overrides)
        logger.info("Updated guild %s setting '%s' = %r", guild_id, key, value)
        return self.get_all(guild_id)

    def update(self, guild_id: int, updates: Dict[str, Any]) -> Dict[str, Any]:
        """Persist multiple per-guild setting overrides atomically."""
        overrides = dict(self._load_overrides(guild_id))
        for k, v in updates.items():
            if v is None:
                overrides.pop(k, None)
            else:
                overrides[k] = v
        self._save_overrides(guild_id, overrides)
        logger.info("Updated guild %s settings: %s", guild_id, list(updates.keys()))
        return self.get_all(guild_id)

    def toggle(self, guild_id: int, key: str, fallback: bool = False) -> bool:
        """Invert a boolean per-guild setting and persist the new value."""
        current = bool(self.get(guild_id, key, fallback))
        new_val = not current
        self.set(guild_id, key, new_val)
        return new_val

    def reset(self, guild_id: int, keys: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """Reset specified keys (or all overrides) back to global defaults."""
        if keys is None:
            overrides: Dict[str, Any] = {}
        else:
            overrides = dict(self._load_overrides(guild_id))
            for k in keys:
                overrides.pop(k, None)
        self._save_overrides(guild_id, overrides)
        logger.info("Reset guild %s settings (keys=%s)", guild_id, list(keys) if keys is not None else "ALL")
        return self.get_all(guild_id)

    def invalidate_cache(self, guild_id: Optional[int] = None) -> None:
        """Clear in-memory cache so settings are reloaded from disk."""
        if guild_id is None:
            self._cache.clear()
        else:
            self._cache.pop(guild_id, None)


def resolve_guild_settings(explicit: Any = None, bot: Any = None) -> Optional[GuildSettingsService]:
    """Return a real GuildSettingsService instance (safely ignoring None or MagicMock attributes)."""
    if isinstance(explicit, GuildSettingsService):
        return explicit
    candidate = getattr(bot, "guild_settings_service", None) if bot is not None else None
    if isinstance(candidate, GuildSettingsService):
        return candidate
    return None


