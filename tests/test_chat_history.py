from __future__ import annotations

import os
import shutil
import tempfile
from unittest.mock import AsyncMock, MagicMock
import pytest
import discord

from services.chat_history import ChatHistoryManager
from cogs.reaction_cog import ReactionCog
from utils.config import Settings


@pytest.fixture
def temp_history_dir():
    temp_dir = tempfile.mkdtemp()
    yield temp_dir
    shutil.rmtree(temp_dir, ignore_errors=True)


def test_chat_history_default_size(temp_history_dir):
    mgr = ChatHistoryManager(storage_dir=temp_history_dir)
    assert mgr.latest_n == 30


def test_add_reaction_to_chat_history(temp_history_dir):
    mgr = ChatHistoryManager(latest_n=30, storage_dir=temp_history_dir)
    guild_id = 12345

    mgr.add_reaction(
        guild_id=guild_id,
        user_name="yoshitaka",
        emoji_str="❤️",
        target_author="タコピー",
        message_snippet="これでおいしいご飯が作れるっピ！",
    )

    history = mgr.get_latest_history(guild_id)
    assert len(history) == 1
    assert history[0]["role"] == "user"
    assert "yoshitaka" in history[0]["content"]
    assert "[reacted ❤️ to タコピー's message to \"これでおいしいご飯が作れるっピ！\"]" in history[0]["content"]

    # Verify disk persistence in temp_history.json
    history_file = mgr._get_history_file(guild_id)
    assert os.path.exists(history_file)


def test_chat_history_trimming(temp_history_dir):
    mgr = ChatHistoryManager(latest_n=5, storage_dir=temp_history_dir)
    guild_id = 999

    # Add 15 user messages (max items should be latest_n * 2 = 10)
    for i in range(15):
        mgr.add_user_message(guild_id, "User", f"Message {i}")

    history = mgr.get_latest_history(guild_id)
    assert len(history) == 10
    assert "Message 5" in history[0]["content"]
    assert "Message 14" in history[-1]["content"]


@pytest.mark.asyncio
async def test_reaction_cog_records_to_chat_history(temp_history_dir):
    mgr = ChatHistoryManager(latest_n=30, storage_dir=temp_history_dir)
    mock_bot = MagicMock()
    mock_bot.user.id = 999999  # Bot's own ID
    mock_provider = MagicMock()

    cog = ReactionCog(
        bot=mock_bot,
        ai_provider=mock_provider,
        history_manager=mgr,
        enabled_default=False,  # auto-mimic disabled, but reaction history should still record!
    )

    # Mock payload from another user
    mock_payload = MagicMock(spec=discord.RawReactionActionEvent)
    mock_payload.guild_id = 777777
    mock_payload.user_id = 111111  # Real user
    mock_payload.channel_id = 222222
    mock_payload.message_id = 333333
    mock_payload.emoji = "🔥"
    mock_payload.member = MagicMock()
    mock_payload.member.display_name = "Alice"

    mock_channel = MagicMock()
    mock_channel.name = "general"
    mock_msg = MagicMock()
    mock_msg.author.display_name = "Bob"
    mock_msg.clean_content = "Check out this track!"
    mock_msg.reactions = []
    mock_channel.fetch_message = AsyncMock(return_value=mock_msg)
    mock_bot.get_channel.return_value = mock_channel

    await cog.on_raw_reaction_add(mock_payload)

    history = mgr.get_latest_history(777777)
    assert len(history) == 1
    assert "Alice" in history[0]["content"]
    assert "[reacted 🔥 to Bob's message to \"Check out this track!\"]" in history[0]["content"]
