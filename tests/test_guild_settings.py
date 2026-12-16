from __future__ import annotations

import json
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from services.guild_settings_service import GuildSettingsService
from services.reaction_trigger_service import ReactionTriggerService
from cogs.reaction_cog import ReactionCog
from services.ai_responder import AIResponder
from services.chat_history import ChatHistoryManager


def test_guild_settings_defaults_and_isolation():
    with tempfile.TemporaryDirectory() as tmpdir:
        gs = GuildSettingsService(base_dir=tmpdir)

        # Default OFF for both reaction triggers and LLM emoji mimicry on unknown guilds
        assert gs.get(1009328318899822622, "reaction_triggers_enabled") is False
        assert gs.get(1009328318899822622, "emoji_mimic_enabled") is False
        assert not (Path(tmpdir) / "1009328318899822622" / "settings.json").exists()

        # Enable only for specific guilds
        gs.update(1390979543564681256, {"reaction_triggers_enabled": True, "emoji_mimic_enabled": True})
        gs.update(1403624515950346260, {"reaction_triggers_enabled": True, "emoji_mimic_enabled": True, "ai_temperature": 0.7})

        # Verify strict guild isolation
        assert gs.get(1390979543564681256, "reaction_triggers_enabled") is True
        assert gs.get(1390979543564681256, "emoji_mimic_enabled") is True
        assert gs.get(1390979543564681256, "ai_temperature") is None

        assert gs.get(1403624515950346260, "ai_temperature") == 0.7
        assert gs.get(1009328318899822622, "reaction_triggers_enabled") is False
        assert gs.get(1009328318899822622, "emoji_mimic_enabled") is False

        # Verify persistence across restarts
        gs2 = GuildSettingsService(base_dir=tmpdir)
        assert gs2.get(1390979543564681256, "emoji_mimic_enabled") is True
        assert gs2.get(1403624515950346260, "ai_temperature") == 0.7
        assert gs2.get(9999999, "emoji_mimic_enabled") is False

        # Toggle and reset
        assert gs2.toggle(1390979543564681256, "listen_all_messages") is True
        assert gs2.get(1390979543564681256, "listen_all_messages") is True
        assert gs2.get(1403624515950346260, "listen_all_messages") is False

        gs2.reset(1403624515950346260)
        assert gs2.get(1403624515950346260, "emoji_mimic_enabled") is False
        assert gs2.get(1403624515950346260, "ai_temperature") is None


def test_reaction_services_respect_guild_settings_defaults():
    with tempfile.TemporaryDirectory() as tmpdir:
        gs = GuildSettingsService(base_dir=tmpdir)
        gs.update(1390979543564681256, {"reaction_triggers_enabled": True, "emoji_mimic_enabled": True})

        trigger_svc = ReactionTriggerService(base_dir=tmpdir, guild_settings=gs, default_enabled=False)
        bot = MagicMock()
        bot.guild_settings_service = gs
        cog = ReactionCog(
            bot=bot,
            ai_provider=MagicMock(),
            history_manager=MagicMock(),
            reaction_trigger_service=trigger_svc,
            guild_settings=gs,
            enabled_default=False,
        )

        # Enabled guild
        assert trigger_svc.is_enabled(1390979543564681256) is True
        assert len(trigger_svc.find_matching_triggers(1390979543564681256, "ぴえん")) == 1
        assert cog.is_enabled(1390979543564681256) is True

        # Other guild stays OFF by default
        assert trigger_svc.is_enabled(1009328318899822622) is False
        assert trigger_svc.find_matching_triggers(1009328318899822622, "ぴえん") == []
        assert cog.is_enabled(1009328318899822622) is False

        # Toggling off syncs both reaction_triggers.json and settings.json
        trigger_svc.set_enabled(1390979543564681256, False)
        assert gs.get(1390979543564681256, "reaction_triggers_enabled") is False
        assert trigger_svc.is_enabled(1390979543564681256) is False


@pytest.mark.asyncio
async def test_ai_responder_forwards_per_guild_overrides():
    with tempfile.TemporaryDirectory() as tmpdir:
        gs = GuildSettingsService(base_dir=tmpdir)
        gs.update(1403624515950346260, {
            "ai_model": "gemini-2.5-flash",
            "ai_temperature": 0.85,
            "system_prompt": "Custom guild persona",
            "use_server_memory": False,
        })

        mock_provider = MagicMock()
        mock_provider.ask_with_history = AsyncMock(return_value="ok")
        mock_memory = MagicMock()
        mock_memory.get_relevant_memory = MagicMock(return_value="SHOULD NOT BE USED")

        responder = AIResponder(
            ai_provider=mock_provider,
            history_manager=ChatHistoryManager(storage_dir=tmpdir),
            memory_service=mock_memory,
            guild_settings=gs,
        )

        msg = MagicMock()
        msg.guild.id = 1403624515950346260
        msg.guild.name = "Test Guild"
        msg.author.display_name = "yoshitaka"
        msg.content = "hello"
        msg.attachments = []
        msg.reference = None

        await responder.get_answer(msg, "hello", add_to_history=False)

        # Memory was disabled for this guild
        mock_memory.get_relevant_memory.assert_not_called()

        # Model, temperature, system_prompt overrides were forwarded
        call_kwargs = mock_provider.ask_with_history.call_args.kwargs
        assert call_kwargs["model_override"] == "gemini-2.5-flash"
        assert call_kwargs["temperature_override"] == 0.85
        assert call_kwargs["system_prompt_override"] == "Custom guild persona"

