from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional

import discord

logger = logging.getLogger(__name__)


class DiscordProgressReporter:
    """Manages a single status message in Discord with rate-limited throttled edits.

    Prevents Discord 429 rate limit errors while providing responsive progress bars.
    Supports both standard text channel messages and Slash Command interactions.
    """

    def __init__(
        self,
        message: Optional[discord.Message] = None,
        interaction: Optional[Any] = None,
        throttle_seconds: float = 1.0,
    ) -> None:
        self.message = message
        self.interaction = interaction
        self.throttle_seconds = throttle_seconds
        self._last_edit_time = 0.0
        self._lock = asyncio.Lock()
        self._last_text = ""
        self.is_finished = False

    @staticmethod
    def render_bar(percent: float, length: int = 10) -> str:
        """Render a clean Unicode progress bar."""
        clamped = max(0.0, min(100.0, float(percent)))
        filled = int(round((clamped / 100.0) * length))
        empty = max(0, length - filled)
        return f"[{'█' * filled}{'░' * empty}] {clamped:.1f}%"

    async def update(
        self,
        stage_text: str,
        percent: Optional[float] = None,
        force: bool = False,
    ) -> None:
        """Update the existing Discord status message with rate-limiting."""
        now = time.time()
        if not force and (now - self._last_edit_time) < self.throttle_seconds:
            return

        bar = f" {self.render_bar(percent)}" if percent is not None else ""
        content = f"{stage_text}{bar}".strip()
        if content == self._last_text and not force:
            return

        async with self._lock:
            # Re-check inside lock
            now = time.time()
            if not force and (now - self._last_edit_time) < self.throttle_seconds:
                return

            try:
                if self.message is not None:
                    await self.message.edit(content=content)
                elif self.interaction is not None:
                    if hasattr(self.interaction, "edit_original_response"):
                        await self.interaction.edit_original_response(content=content)
                    elif hasattr(self.interaction, "followup") and hasattr(self.interaction.followup, "edit_message"):
                        # If a message_id is known or default
                        pass
                self._last_edit_time = time.time()
                self._last_text = content
            except discord.HTTPException as exc:
                logger.debug("Failed to edit Discord progress message: %s", exc)
            except Exception as exc:
                logger.warning("Unexpected error updating progress: %s", exc)

    async def finish(self, final_text: str = "✅ 處理完成！") -> None:
        """Finalize progress message immediately without throttling."""
        self.is_finished = True
        await self.update(stage_text=final_text, percent=100.0, force=True)

