from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Set, Tuple

import discord
from discord import app_commands
from discord.ext import commands

from services.reaction_trigger_service import ReactionTriggerService

if TYPE_CHECKING:
    from services.providers.base import BaseAIProvider
    from services.chat_history import ChatHistoryManager

logger = logging.getLogger(__name__)


class ReactionCog(commands.Cog, name="Reaction"):
    """Cog for LLM-driven contextual emoji reactions with custom server emoji support and memory."""

    APPROVED_EMOJIS = [
        "🔥", "😱", "✅", "🥺", "😳", "🤔", "❤️", "🛐", "🥶", "💀", "💩", "😭"
    ]
    BANNED_EMOJIS = {"🐙", ":octopus:", "octopus"}

    def __init__(
        self,
        bot: commands.Bot,
        ai_provider: BaseAIProvider,
        history_manager: ChatHistoryManager,
        reaction_trigger_service: Optional[ReactionTriggerService] = None,
        guild_settings: Optional[Any] = None,
        enabled_default: bool = False,
        keyword_delay_range: Tuple[float, float] = (1.0, 10.0),
    ) -> None:
        self.bot = bot
        self.ai_provider = ai_provider
        self.history_manager = history_manager
        from services.guild_settings_service import resolve_guild_settings
        self.guild_settings = resolve_guild_settings(guild_settings, bot)
        self.trigger_service = reaction_trigger_service or getattr(bot, "reaction_trigger_service", None) or ReactionTriggerService(guild_settings=self.guild_settings)
        self.enabled_default = enabled_default
        self.keyword_delay_range = keyword_delay_range

        # Per-guild toggle overrides fallback when guild_settings is absent (unit tests)
        self._guild_toggles: Dict[int, bool] = {}

        # Token-saving cache: set of message IDs already evaluated or reacted to
        self._reacted_message_ids: Set[int] = set()

        # Channel cooldown timestamps: channel_id -> last_eval_time (5-second throttle)
        self._channel_cooldown: Dict[int, float] = {}

    def is_enabled(self, guild_id: Optional[int]) -> bool:
        """Check if LLM contextual emoji mimicry is enabled for this guild."""
        if guild_id:
            if guild_id in self._guild_toggles:
                return self._guild_toggles[guild_id]
            if self.guild_settings is not None:
                return bool(self.guild_settings.get(guild_id, "emoji_mimic_enabled", self.enabled_default))
        return self.enabled_default

    @classmethod
    def is_valid_discord_emoji(cls, emoji_str: str) -> bool:
        """Validate if a string is a genuine Unicode emoji and NOT a text kaomoji."""
        if not emoji_str or not emoji_str.strip():
            return False
        clean = emoji_str.strip()
        # Reject text containing letters, numbers, CJK, or fullwidth punctuation (e.g. ；₃； or (つд⊂))
        if re.search(r"[a-zA-Z0-9\u4e00-\u9fff\u3040-\u30ff\uff00-\uffef\u2000-\u206f\(\)\[\]\{\}\;\:\,\.\'\"]", clean):
            return False
        # Must contain valid emoji range codepoints
        return any(
            0x1F000 <= ord(c) <= 0x1FAFF or
            0x2600 <= ord(c) <= 0x27BF or
            0x2300 <= ord(c) <= 0x23FF or
            ord(c) in (0x203C, 0x2049, 0x00A9, 0x00AE)
            for c in clean
        )

    def _resolve_emoji(self, raw_emoji: str, guild: Optional[discord.Guild]) -> Any:
        """Resolve raw emoji to a discord.Emoji or standard unicode emoji. Rejects kaomojis and banned emojis."""
        if not raw_emoji:
            return None

        clean_name = raw_emoji.strip().strip(":")

        # 1. Match custom emoji by name or full mention in guild
        if guild and guild.emojis:
            for e in guild.emojis:
                if clean_name.lower() == e.name.lower() or str(e) == raw_emoji.strip():
                    return e

            # Match custom emoji format <:name:id>
            match = re.search(r"<a?:(\w+):(\d+)>", raw_emoji)
            if match:
                emoji_id = int(match.group(2))
                custom = discord.utils.get(guild.emojis, id=emoji_id)
                if custom:
                    return custom

        # 2. Reject banned emojis like octopus
        if raw_emoji in self.BANNED_EMOJIS or clean_name.lower() == "octopus":
            logger.info("Banned emoji %s rejected; substituting with approved emoji 🔥", raw_emoji)
            return "🔥"

        # 3. Validate standard Unicode emoji; reject text kaomojis like ；₃；
        if self.is_valid_discord_emoji(raw_emoji):
            return raw_emoji.strip()

        logger.warning("Rejected non-Discord emoji / kaomoji: %r. Falling back to 🔥", raw_emoji)
        return "🔥"

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        """Listen for real-time reactions and trigger LLM contextual reaction decision."""
        guild = self.bot.get_guild(payload.guild_id) if payload.guild_id else None
        guild_name = guild.name if guild else str(payload.guild_id or "DM")

        channel = self.bot.get_channel(payload.channel_id)
        if not channel:
            try:
                channel = await self.bot.fetch_channel(payload.channel_id)
            except Exception:
                channel = None

        channel_name = getattr(channel, "name", str(payload.channel_id))

        message: Optional[discord.Message] = None
        if channel and hasattr(channel, "fetch_message"):
            try:
                message = await channel.fetch_message(payload.message_id)
            except Exception:
                message = None

        user_name = str(payload.user_id)
        if payload.member:
            user_name = payload.member.display_name
        elif message and message.author.id == payload.user_id:
            user_name = message.author.display_name

        msg_preview = ""
        author_name = "Unknown"
        if message:
            author_name = message.author.display_name
            msg_preview = message.clean_content or message.content or "[Attachment/Embed]"
            msg_preview = msg_preview.replace("\n", " ").strip()
            if len(msg_preview) > 120:
                msg_preview = msg_preview[:120] + "..."

        # 0. Rich reaction event logging with real message content, channel, and guild name
        if msg_preview:
            logger.info(
                "User reaction event: '%s' reacted with %s to %s's message in #%s (%s):\n  Message: \"%s\"",
                user_name,
                payload.emoji,
                author_name,
                channel_name,
                guild_name,
                msg_preview
            )
        else:
            logger.info(
                "User reaction event: '%s' (ID: %s) reacted with %s on message %s in #%s (%s)",
                user_name,
                payload.user_id,
                payload.emoji,
                payload.message_id,
                channel_name,
                guild_name
            )

        # 1. Ignore bot's own reactions to prevent loops
        if self.bot.user and payload.user_id == self.bot.user.id:
            return

        # 2. Record user emoji reaction to conversation history
        guild_id = payload.guild_id or 0
        if guild_id and self.history_manager:
            emoji_repr = str(payload.emoji)
            snippet = msg_preview[:80] if msg_preview else ""
            try:
                self.history_manager.add_reaction(
                    guild_id=guild_id,
                    user_name=user_name,
                    emoji_str=emoji_repr,
                    target_author=author_name,
                    message_snippet=snippet,
                )
                logger.info(
                    "Recorded reaction [%s] by %s into chat history for guild %s",
                    emoji_repr, user_name, guild_id
                )
            except Exception as exc:
                logger.warning("Failed to record reaction in chat history: %s", exc)

        # 3. Check if emoji mimicry feature is enabled
        if not self.is_enabled(payload.guild_id):
            return

        # 3. Token-saving Check 1: Message already evaluated in memory cache
        if payload.message_id in self._reacted_message_ids:
            return

        # 4. Debounce check: 5-second cooldown per channel
        now = time.time()
        last_eval = self._channel_cooldown.get(payload.channel_id, 0.0)
        if now - last_eval < 5.0:
            return

        if not channel or not isinstance(channel, (discord.TextChannel, discord.Thread)):
            return

        if not message:
            return

        # 5. Token-saving Check 2: If bot already reacted with ANY emoji on this message, skip!
        if any(r.me for r in message.reactions):
            self._reacted_message_ids.add(payload.message_id)
            return

        # Mark as evaluated to save tokens on any subsequent reactions to this message
        self._reacted_message_ids.add(payload.message_id)
        self._channel_cooldown[payload.channel_id] = now

        # Prune memory cache if it grows too large
        if len(self._reacted_message_ids) > 1000:
            self._reacted_message_ids = set(list(self._reacted_message_ids)[-500:])

        # Collect server custom emojis
        guild = message.guild
        custom_sample = [f":{e.name}:" for e in (guild.emojis[:30] if guild else [])]

        # Launch background non-blocking evaluation
        asyncio.create_task(
            self._process_reaction_evaluation(
                message=message,
                payload=payload,
                custom_emojis_sample=", ".join(custom_sample)
            )
        )

    async def _process_reaction_evaluation(
        self,
        message: discord.Message,
        payload: discord.RawReactionActionEvent,
        custom_emojis_sample: str
    ) -> None:
        """Query LLM for contextual decision, delay non-blockingly, react, and store memory."""
        try:
            bot_name = self.bot.user.name if self.bot.user else "AI"
            author_name = message.author.display_name
            content = message.clean_content or "[No text / attachment]"
            react_emoji_str = str(payload.emoji)

            approved_pool_str = " ".join(self.APPROVED_EMOJIS)
            prompt = (
                f"You are {bot_name}, a Discord AI assistant. A user just added an emoji reaction to a message.\n"
                f"Author: {author_name}\n"
                f"Message Content: \"{content[:1000]}\"\n"
                f"Reaction added by user: {react_emoji_str}\n"
                f"Available server custom emojis: [{custom_emojis_sample}]\n\n"
                "Decide whether you want to react to this message based on the context and your character personality:\n"
                "- If you want to react, pick an emoji.\n"
                "  CRITICAL EMOJI RULES:\n"
                "  1. STRICTLY FORBIDDEN: NEVER use 🐙 (octopus emoji). NEVER use text kaomojis (such as ；₃； or (つд⊂)).\n"
                "  2. Choose an emoji ONLY from this approved pool, or from the server's custom emojis, or match the user's reaction if it fits:\n"
                f"     Approved pool: {approved_pool_str}\n"
                f"     Server custom emojis: [{custom_emojis_sample}]\n"
                "- If you don't feel like reacting, or the context isn't interesting/relevant, set should_react to false. (Basically you have to react).\n"
                "- delay_seconds: Choose an integer between 2 and 60 (e.g. 2-8s for funny/exciting reactions, 20-60s for casual ones).\n"
                "- reason: A concise 1-sentence explanation of why you chose this reaction or how you felt.\n\n"
                "Respond ONLY with a valid JSON object matching this schema:\n"
                "{\n"
                "  \"should_react\": true,\n"
                "  \"emoji\": \"🔥\",\n"
                "  \"delay_seconds\": 2,\n"
                "  \"reason\": \"Because this artwork is incredible!\"\n"
                "}"
            )

            raw_response = await asyncio.wait_for(self.ai_provider.ask_text(prompt), timeout=12.0)
            json_match = re.search(r"\{[\s\S]*\}", raw_response)
            if not json_match:
                return

            decision: Dict[str, Any] = json.loads(json_match.group(0))
            if not decision.get("should_react", False):
                logger.info("LLM decided not to react to message %s", message.id)
                return

            raw_emoji = str(decision.get("emoji") or react_emoji_str).strip()
            if raw_emoji in self.BANNED_EMOJIS or raw_emoji.lower() == ":octopus:":
                logger.info("Banned octopus emoji selected by LLM; replacing with 🔥")
                raw_emoji = "🔥"

            delay = max(2, min(int(decision.get("delay_seconds", 5)), 120))
            reason = str(decision.get("reason") or "Felt like reacting")

            logger.info(
                "LLM scheduled reaction '%s' to message %s in %ds (Reason: %s)",
                raw_emoji, message.id, delay, reason
            )

            # Non-blocking async sleep
            await asyncio.sleep(delay)

            # Resolve emoji (support custom server emojis)
            target_emoji = self._resolve_emoji(raw_emoji, message.guild)
            if not target_emoji:
                return

            # Check if message is still accessible and not already reacted
            try:
                refreshed_msg = await message.channel.fetch_message(message.id)
                if not any(r.me for r in refreshed_msg.reactions):
                    await refreshed_msg.add_reaction(target_emoji)
                    logger.info("Successfully added reaction %s to message %s", target_emoji, message.id)

                    # Persist reaction memory into ChatHistoryManager so the AI remembers it
                    guild_id = message.guild.id if message.guild else 0
                    snippet = (message.clean_content or "message")[:80].replace("\n", " ")
                    memory_note = (
                        f"[Bot Reaction] I reacted with {raw_emoji} to {author_name}'s message: "
                        f"\"{snippet}\" (Reason: {reason})"
                    )
                    self.history_manager.add_assistant_message(
                        guild_id=guild_id,
                        bot_name=bot_name,
                        content=memory_note
                    )
            except discord.HTTPException as exc:
                if exc.code == 10014:
                    logger.warning("Discord rejected emoji %s (10014 Unknown Emoji): %s", target_emoji, exc)
                else:
                    logger.warning("Failed to add reaction %s to message %s: %s", target_emoji, message.id, exc)
            except discord.Forbidden as exc:
                logger.warning("Missing permission to add reaction %s to message %s: %s", target_emoji, message.id, exc)

        except Exception as exc:
            logger.debug("Error during reaction evaluation for message %s: %s", message.id, exc)

    # ==========================================
    # Keyword-Triggered Emoji Reactions Pipeline
    # ==========================================

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> Optional[asyncio.Task]:
        """Listen for messages containing configured keywords and schedule delayed emoji reactions."""
        if not message.guild:
            return None
        if self.bot.user and message.author.id == self.bot.user.id:
            return None
        if message.author.bot:
            return None

        guild_id = message.guild.id
        if not self.trigger_service.is_enabled(guild_id):
            return None

        matches = self.trigger_service.find_matching_triggers(guild_id, message.content)
        if not matches:
            return None

        # Launch background reaction task with random jitter delay (1s ~ 10s)
        task = asyncio.create_task(
            self._process_keyword_reaction(message, matches)
        )
        self._last_keyword_task = task
        return task

    async def _process_keyword_reaction(
        self,
        message: discord.Message,
        matches: List[Tuple[str, str]],
        delay_range: Optional[Tuple[float, float]] = None,
    ) -> None:
        """Wait for a random delay (1s ~ 10s) and add keyword-triggered emoji reactions non-blockingly."""
        low, high = delay_range or self.keyword_delay_range
        delay = round(random.uniform(low, high), 1) if high > low else low
        logger.info(
            "Keyword trigger matched %d rule(s) on message %s by %s. Scheduling reaction in %.1fs.",
            len(matches), message.id, message.author.display_name, delay
        )

        if delay > 0:
            try:
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                return

        # Check if message is still accessible and not deleted
        refreshed_msg: discord.Message = message
        if hasattr(message.channel, "fetch_message"):
            try:
                refreshed_msg = await message.channel.fetch_message(message.id)
            except (discord.NotFound, discord.HTTPException):
                logger.debug(
                    "Message %s was deleted or inaccessible after %.1fs delay; skipping reaction.",
                    message.id, delay
                )
                return
            except Exception:
                refreshed_msg = message

        reacted_emojis: Set[str] = set()
        for kw, raw_emoji in matches:
            if raw_emoji.lower() in ("auto", "bot", "ai"):
                resolved_str = self.trigger_service.resolve_auto_emoji(kw, refreshed_msg.content)
            else:
                resolved_str = raw_emoji

            target_emoji = self._resolve_emoji(resolved_str, refreshed_msg.guild)
            if not target_emoji or str(target_emoji) in reacted_emojis:
                continue

            # Check if bot already reacted with this emoji
            if hasattr(refreshed_msg, "reactions") and any(
                r.me and str(r.emoji) == str(target_emoji) for r in refreshed_msg.reactions
            ):
                continue

            try:
                await refreshed_msg.add_reaction(target_emoji)
                reacted_emojis.add(str(target_emoji))
                logger.info(
                    "Keyword triggered reaction [%s] added to message %s by %s after %.1fs delay (keyword: '%s')",
                    target_emoji, refreshed_msg.id, refreshed_msg.author.display_name, delay, kw
                )
            except discord.HTTPException as exc:
                logger.warning("Failed to add delayed keyword reaction %s: %s", target_emoji, exc)
            except Exception as exc:
                logger.debug("Unexpected error adding delayed keyword reaction: %s", exc)

    # ==========================================
    # Keyword Trigger CRUD Slash Commands
    # ==========================================

    reaction_trigger = app_commands.Group(
        name="reaction_trigger",
        description="管理關鍵字自動表情符號反應 (Manage keyword-triggered emoji reactions)"
    )

    @reaction_trigger.command(name="add", description="新增或修改關鍵字觸發表情符號 (Add or update a keyword emoji trigger)")
    @app_commands.describe(
        keyword="要觸發的關鍵字 (例如: 屁眼、ぴえん、感謝)",
        emoji="要反應的表情符號 (可填 Unicode 表情如 🥺，伺服器自定義表情，或輸入 'auto' / 'bot' 由 AI 決定)"
    )
    async def add_trigger(self, interaction: discord.Interaction, keyword: str, emoji: str) -> None:
        guild_id = interaction.guild_id or 0
        if not guild_id:
            await interaction.response.send_message("⚠️ 此指令只能在伺服器中使用。", ephemeral=True)
            return

        clean_kw = keyword.strip()
        clean_emoji = emoji.strip()

        if clean_emoji.lower() in ("auto", "bot", "ai"):
            display_emoji = "🤖 (Bot 自選)"
        else:
            resolved = self._resolve_emoji(clean_emoji, interaction.guild)
            display_emoji = str(resolved) if resolved else clean_emoji

        self.trigger_service.add_trigger(guild_id, clean_kw, clean_emoji)
        await interaction.response.send_message(
            f"✅ **已設定關鍵字反應**：當訊息包含「**{clean_kw}**」時，將自動反應 {display_emoji}",
            ephemeral=True
        )

    @reaction_trigger.command(name="remove", description="刪除關鍵字觸發表情符號 (Remove a keyword emoji trigger)")
    @app_commands.describe(keyword="要刪除的關鍵字")
    async def remove_trigger(self, interaction: discord.Interaction, keyword: str) -> None:
        guild_id = interaction.guild_id or 0
        if not guild_id:
            await interaction.response.send_message("⚠️ 此指令只能在伺服器中使用。", ephemeral=True)
            return

        success = self.trigger_service.remove_trigger(guild_id, keyword)
        if success:
            await interaction.response.send_message(
                f"✅ **已刪除關鍵字反應**：「**{keyword.strip()}**」",
                ephemeral=True
            )
        else:
            await interaction.response.send_message(
                f"⚠️ 找不到關鍵字「**{keyword.strip()}**」的反應設定。",
                ephemeral=True
            )

    @reaction_trigger.command(name="list", description="列出本伺服器所有設定的關鍵字表情反應 (List all keyword triggers)")
    async def list_triggers(self, interaction: discord.Interaction) -> None:
        guild_id = interaction.guild_id or 0
        if not guild_id:
            await interaction.response.send_message("⚠️ 此指令只能在伺服器中使用。", ephemeral=True)
            return

        triggers = self.trigger_service.get_triggers(guild_id)
        enabled = self.trigger_service.is_enabled(guild_id)
        status_text = "🟢 開啟中 (Enabled)" if enabled else "🔴 已停用 (Disabled)"

        if not triggers:
            await interaction.response.send_message(
                f"📋 **本伺服器關鍵字反應清單**（狀態：{status_text}）\n目前沒有設定任何關鍵字反應。",
                ephemeral=True
            )
            return

        lines = [f"📋 **本伺服器關鍵字反應清單**（狀態：{status_text}，共 {len(triggers)} 組）："]
        for kw, emo in triggers.items():
            if emo.lower() in ("auto", "bot", "ai"):
                emo_display = "🤖 (Bot 自選)"
            else:
                resolved = self._resolve_emoji(emo, interaction.guild)
                emo_display = str(resolved) if resolved else emo
            lines.append(f"- **{kw}** ➔ {emo_display}")

        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    @reaction_trigger.command(name="reset", description="重設關鍵字反應為預設值 (Reset triggers to default)")
    async def reset_triggers(self, interaction: discord.Interaction) -> None:
        guild_id = interaction.guild_id or 0
        if not guild_id:
            await interaction.response.send_message("⚠️ 此指令只能在伺服器中使用。", ephemeral=True)
            return

        self.trigger_service.reset_triggers(guild_id)
        await interaction.response.send_message(
            "✅ 已將關鍵字反應重設為預設值：\n"
            "- **屁眼** ➔ 🥺\n"
            "- **皮炎** ➔ 🥺\n"
            "- **ぴえん** ➔ 🥺",
            ephemeral=True
        )

    @reaction_trigger.command(name="toggle", description="開啟或關閉關鍵字表情反應功能 (Enable/disable keyword triggers)")
    @app_commands.describe(enable="True 為開啟，False 為關閉")
    async def toggle_triggers(self, interaction: discord.Interaction, enable: bool) -> None:
        guild_id = interaction.guild_id or 0
        if not guild_id:
            await interaction.response.send_message("⚠️ 此指令只能在伺服器中使用。", ephemeral=True)
            return

        self.trigger_service.set_enabled(guild_id, enable)
        status_text = "開啟 (Enabled)" if enable else "關閉 (Disabled)"
        await interaction.response.send_message(
            f"✅ 關鍵字表情反應功能已**{status_text}**。",
            ephemeral=True
        )

    @app_commands.command(
        name="toggle_emoji_mimic",
        description="Enable or disable LLM contextual emoji reactions for this server."
    )
    @app_commands.describe(enable="Set to True to enable, False to disable")
    async def toggle_emoji_mimic(self, interaction: discord.Interaction, enable: bool) -> None:
        """Toggle contextual emoji reactions for current guild (persisted to settings.json)."""
        guild_id = interaction.guild_id if interaction.guild else 0
        self._guild_toggles[guild_id] = enable
        if self.guild_settings is not None and guild_id:
            self.guild_settings.set(guild_id, "emoji_mimic_enabled", enable)
        status_text = "Enabled (開啟)" if enable else "Disabled (關閉)"
        await interaction.response.send_message(
            f"✅ Contextual Emoji Reactions are now **{status_text}** for this server (saved to `settings.json`).",
            ephemeral=True
        )


async def setup(bot: commands.Bot) -> None:
    ai_responder = getattr(bot, "ai_responder", None)
    ai_provider = getattr(bot, "ai_provider", None) or (getattr(ai_responder, "ai_provider", None) if ai_responder else None)
    hist = getattr(bot, "history_manager", None) or (getattr(ai_responder, "history_manager", None) if ai_responder else None)
    settings = getattr(bot, "_settings", None) or getattr(bot, "settings", None)
    enabled_default = getattr(settings, "enable_emoji_mimic", False)
    trigger_service = getattr(bot, "reaction_trigger_service", None)
    guild_settings = getattr(bot, "guild_settings_service", None)

    if ai_provider and hist:
        await bot.add_cog(ReactionCog(
            bot=bot,
            ai_provider=ai_provider,
            history_manager=hist,
            reaction_trigger_service=trigger_service,
            guild_settings=guild_settings,
            enabled_default=enabled_default
        ))
        logger.info("Loaded ReactionCog successfully.")
    else:
        logger.warning(
            "ReactionCog setup skipped: ai_provider=%s, history_manager=%s",
            bool(ai_provider),
            bool(hist)
        )