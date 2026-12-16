from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from services.reaction_trigger_service import ReactionTriggerService, DEFAULT_TRIGGERS
from cogs.reaction_cog import ReactionCog


def test_reaction_trigger_service_defaults():
    with tempfile.TemporaryDirectory() as tmpdir:
        svc = ReactionTriggerService(base_dir=tmpdir)
        guild_id = 12345

        # Check default triggers (disabled by default for new guilds)
        triggers = svc.get_triggers(guild_id)
        assert triggers == DEFAULT_TRIGGERS
        assert triggers.get("屁眼") == "🥺"
        assert triggers.get("皮炎") == "🥺"
        assert triggers.get("ぴえん") == "🥺"
        assert svc.is_enabled(guild_id) is False
        assert svc.find_matching_triggers(guild_id, "ぴえん") == []


def test_reaction_trigger_service_crud():
    with tempfile.TemporaryDirectory() as tmpdir:
        svc = ReactionTriggerService(base_dir=tmpdir)
        guild_id = 99999

        # Add trigger
        svc.add_trigger(guild_id, "草", "💀")
        triggers = svc.get_triggers(guild_id)
        assert triggers["草"] == "💀"

        # Check persistence
        svc2 = ReactionTriggerService(base_dir=tmpdir)
        triggers2 = svc2.get_triggers(guild_id)
        assert triggers2["草"] == "💀"

        # Remove trigger
        removed = svc2.remove_trigger(guild_id, "草")
        assert removed is True
        assert "草" not in svc2.get_triggers(guild_id)

        # Reset triggers
        svc2.reset_triggers(guild_id)
        assert svc2.get_triggers(guild_id) == DEFAULT_TRIGGERS

        # Toggle enabled
        svc2.set_enabled(guild_id, False)
        assert svc2.is_enabled(guild_id) is False
        assert svc2.find_matching_triggers(guild_id, "這真是太ぴえん了") == []


def test_reaction_trigger_matching():
    with tempfile.TemporaryDirectory() as tmpdir:
        svc = ReactionTriggerService(base_dir=tmpdir)
        guild_id = 88888
        svc.set_enabled(guild_id, True)

        # Test matching default keywords
        matches = svc.find_matching_triggers(guild_id, "今天肚子好痛，屁眼很不舒服")
        assert len(matches) == 1
        assert matches[0] == ("屁眼", "🥺")

        matches_pien = svc.find_matching_triggers(guild_id, "マジでぴえんだよ")
        assert len(matches_pien) == 1
        assert matches_pien[0] == ("ぴえん", "🥺")

        # Test auto emoji resolution
        auto_emoji = ReactionTriggerService.resolve_auto_emoji("屁眼", "痛死了")
        assert auto_emoji == "🥺"

        fire_emoji = ReactionTriggerService.resolve_auto_emoji("太神了", "這首曲子超猛")
        assert fire_emoji == "🔥"


@pytest.mark.asyncio
async def test_reaction_cog_keyword_listener():
    with tempfile.TemporaryDirectory() as tmpdir:
        svc = ReactionTriggerService(base_dir=tmpdir)
        svc.set_enabled(777777, True)
        bot = MagicMock()
        bot.user.id = 111111111111111111

        ai_provider = MagicMock()
        history_manager = MagicMock()

        cog = ReactionCog(
            bot=bot,
            ai_provider=ai_provider,
            history_manager=history_manager,
            reaction_trigger_service=svc,
            keyword_delay_range=(0.0, 0.0),  # Instant for unit test
        )

        # Create mock message with guild and keyword "ぴえん"
        msg = MagicMock()
        msg.author.id = 222222222222222222
        msg.author.bot = False
        msg.guild.id = 777777
        msg.guild.emojis = []
        msg.reactions = []
        msg.content = "今天考試不及格… ぴえん (つд⊂)"
        msg.add_reaction = AsyncMock()
        msg.channel.fetch_message = AsyncMock(return_value=msg)

        task = await cog.on_message(msg)
        assert task is not None
        await task

        msg.add_reaction.assert_awaited_once_with("🥺")


@pytest.mark.asyncio
async def test_reaction_cog_keyword_random_delay():
    with tempfile.TemporaryDirectory() as tmpdir:
        svc = ReactionTriggerService(base_dir=tmpdir)
        svc.set_enabled(777777, True)
        bot = MagicMock()
        bot.user.id = 111111111111111111

        ai_provider = MagicMock()
        history_manager = MagicMock()

        cog = ReactionCog(
            bot=bot,
            ai_provider=ai_provider,
            history_manager=history_manager,
            reaction_trigger_service=svc,
            keyword_delay_range=(1.0, 10.0),
        )

        msg = MagicMock()
        msg.author.id = 222222222222222222
        msg.author.bot = False
        msg.guild.id = 777777
        msg.guild.emojis = []
        msg.reactions = []
        msg.content = "屁眼痛痛"
        msg.add_reaction = AsyncMock()
        msg.channel.fetch_message = AsyncMock(return_value=msg)

        from unittest.mock import patch
        with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            task = await cog.on_message(msg)
            assert task is not None
            await task

            mock_sleep.assert_awaited_once()
            slept_delay = mock_sleep.call_args[0][0]
            assert 1.0 <= slept_delay <= 10.0
            msg.add_reaction.assert_awaited_once_with("🥺")


