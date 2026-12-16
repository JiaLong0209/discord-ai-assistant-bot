from __future__ import annotations

import io
import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from services.memory_service import MemoryService
from services.ai_responder import AIResponder
from utils.discord_context import GuildContext, require_service

logger = logging.getLogger(__name__)


class MemoryCog(commands.Cog, name="Memory"):
    """Cog for managing persistent server memory (memory.md)."""

    def __init__(
        self,
        bot: commands.Bot,
        memory_service: Optional[MemoryService] = None,
        responder: Optional[AIResponder] = None,
        threshold_len: int = 1800,
        preview_len: int = 1500
    ) -> None:
        self.bot = bot
        self.memory_service = memory_service
        self.responder = responder
        self.threshold_len = threshold_len
        self.preview_len = preview_len

    memory_group = app_commands.Group(name="memory", description="Manage persistent server memory (memory.md)")

    @memory_group.command(name="show", description="Show current server memory (memory.md).")
    async def memory_show(self, interaction: discord.Interaction) -> None:
        if not await require_service(interaction, self.memory_service, "Memory service"):
            return

        ctx = GuildContext.from_interaction(interaction)
        memory_content = self.memory_service.get_memory(ctx.id, ctx.name)

        if len(memory_content) <= self.threshold_len:
            await interaction.response.send_message(f"```markdown\n{memory_content}\n```", ephemeral=False)
        else:
            file = discord.File(io.BytesIO(memory_content.encode("utf-8")), filename="memory.md")
            summary = memory_content[:self.preview_len] + "\n\n*(Full memory attached below)*"
            await interaction.response.send_message(f"```markdown\n{summary}\n```", file=file, ephemeral=False)

    @memory_group.command(name="add", description="Add a note or fact to this server's memory.")
    async def memory_add(self, interaction: discord.Interaction, note: str) -> None:
        if not await require_service(interaction, self.memory_service, "Memory service"):
            return

        ctx = GuildContext.from_interaction(interaction)
        self.memory_service.add_custom_memory(ctx.id, note, ctx.name)
        await interaction.response.send_message(f"Added to server memory:\n> {note.strip()}")

    @memory_group.command(name="clear", description="Clear or reset this server's memory.md.")
    async def memory_clear(self, interaction: discord.Interaction) -> None:
        if not await require_service(interaction, self.memory_service, "Memory service"):
            return

        ctx = GuildContext.from_interaction(interaction)
        self.memory_service.clear_memory(ctx.id, ctx.name)
        await interaction.response.send_message(f"Server memory for **{ctx.name}** has been reset to defaults.")

    @memory_group.command(name="update", description="Consolidate and compact recent conversations into memory.md.")
    async def memory_update(self, interaction: discord.Interaction) -> None:
        if not await require_service(interaction, self.memory_service, "Memory service"):
            return
        if not await require_service(interaction, self.responder, "AI Responder"):
            return

        ctx = GuildContext.from_interaction(interaction)
        await interaction.response.defer(thinking=True)

        history = self.responder.history_manager.get_latest_history(ctx.id)
        if not history:
            await interaction.followup.send("No recent conversation history to consolidate.")
            return

        updated_memory = await self.memory_service.consolidate_memory(
            guild_id=ctx.id,
            guild_name=ctx.name,
            ai_provider=self.responder.ai_provider,
            recent_messages=history
        )

        if len(updated_memory) <= self.threshold_len:
            await interaction.followup.send(f"Memory updated and compacted:\n```markdown\n{updated_memory}\n```")
        else:
            file = discord.File(io.BytesIO(updated_memory.encode("utf-8")), filename="memory.md")
            summary = updated_memory[:self.preview_len] + "\n\n*(Full memory attached below)*"
            await interaction.followup.send(f"Memory updated and compacted:\n```markdown\n{summary}\n```", file=file)

    @app_commands.command(name="toggle_memory", description="Toggle whether AI uses persistent server memory (memory.md) for this server.")
    async def toggle_memory(self, interaction: discord.Interaction) -> None:
        ctx = GuildContext.from_interaction(interaction)
        from services.guild_settings_service import resolve_guild_settings
        gs = resolve_guild_settings(None, self.bot)
        if gs is not None and ctx.id:
            fallback = self.responder.use_server_memory if self.responder else True
            new_val = gs.toggle(ctx.id, "use_server_memory", fallback=fallback)
            status = "enabled" if new_val else "disabled"
        elif self.responder:
            self.responder.use_server_memory = not self.responder.use_server_memory
            status = "enabled" if self.responder.use_server_memory else "disabled"
        else:
            status = "unavailable"
        await interaction.response.send_message(f"Server memory injection for **{ctx.name}** is now **{status}**.")

    @memory_group.command(
        name="toggle_rag",
        description="開啟或關閉 Memory 向量 RAG 檢索 (Enable or disable Memory RAG retrieval)"
    )
    @app_commands.describe(enable="True 為開啟 RAG 向量過濾，False 為關閉 (回退完整注入全檔)")
    async def toggle_rag_command(self, interaction: discord.Interaction, enable: bool) -> None:
        if not await require_service(interaction, self.memory_service, "Memory service"):
            return

        ctx = GuildContext.from_interaction(interaction)
        self.memory_service.set_rag_enabled(ctx.id, enable)
        status_text = "🟢 開啟 (Enabled - 向量精準檢索)" if enable else "🔴 關閉 (Disabled - 注入完整 memory.md)"
        await interaction.response.send_message(
            f"✅ 本伺服器 Memory RAG 向量檢索已切換為：**{status_text}**。\n"
            f"> 當 RAG 關閉時，對話將 100% 採用原始模式注入完整 `memory.md`。",
            ephemeral=True
        )


async def setup(bot: commands.Bot) -> None:
    memory_service = getattr(bot, "memory_service", None)
    responder = getattr(bot, "ai_responder", None)
    settings = getattr(bot, "settings", getattr(bot, "_settings", None))
    threshold_len = settings.discord_safe_send_len if settings else 1800
    preview_len = settings.discord_preview_len if settings else 1500
    await bot.add_cog(MemoryCog(
        bot=bot,
        memory_service=memory_service,
        responder=responder,
        threshold_len=threshold_len,
        preview_len=preview_len
    ))

