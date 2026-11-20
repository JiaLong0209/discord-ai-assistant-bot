from __future__ import annotations

import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from services.blacklist_service import BlacklistService

logger = logging.getLogger(__name__)


class BlacklistView(discord.ui.View):
    """Interactive Discord UI View with dropdowns and buttons for managing the blacklist."""

    def __init__(self, cog: "BlacklistCog", guild_id: int) -> None:
        super().__init__(timeout=180.0)
        self.cog = cog
        self.guild_id = guild_id
        self._rebuild_components()

    def _rebuild_components(self) -> None:
        self.clear_items()

        # 1. User/Bot Picker Dropdown (UserSelect)
        user_select = discord.ui.UserSelect(
            placeholder="➕ 選擇成員或機器人加入黑名單...",
            min_values=1,
            max_values=1,
            row=0
        )
        user_select.callback = self._on_user_select
        self.add_item(user_select)

        # 2. StringSelect to remove existing blacklisted entries
        entries = self.cog.blacklist_service.get_entries(self.guild_id)
        if entries:
            options = []
            for item in entries[:25]:  # Discord select menu limit is 25 options
                item_id = item.get("id")
                name = item.get("name") or "Unknown"
                label = f"{name} ({item_id})" if item_id else name
                val = str(item_id) if item_id else name
                options.append(discord.SelectOption(
                    label=label[:100],
                    value=val[:100],
                    description=f"Added: {item.get('added_at', '')}"[:100],
                    emoji="🚫"
                ))

            remove_select = discord.ui.Select(
                placeholder="➖ 選擇已黑名單項目將其移出...",
                min_values=1,
                max_values=1,
                options=options,
                row=1
            )
            remove_select.callback = self._on_remove_select
            self.add_item(remove_select)
        else:
            disabled_select = discord.ui.Select(
                placeholder="➖ 目前無黑名單項目 (Blacklist is empty)",
                disabled=True,
                options=[discord.SelectOption(label="Empty", value="empty")],
                row=1
            )
            self.add_item(disabled_select)

        # 3. Clear All Button
        clear_btn = discord.ui.Button(
            label="清空黑名單",
            style=discord.ButtonStyle.danger,
            emoji="🗑️",
            row=2,
            disabled=(len(entries) == 0)
        )
        clear_btn.callback = self._on_clear_click
        self.add_item(clear_btn)

        # 4. Refresh Button
        refresh_btn = discord.ui.Button(
            label="重新整理",
            style=discord.ButtonStyle.secondary,
            emoji="🔄",
            row=2
        )
        refresh_btn.callback = self._on_refresh_click
        self.add_item(refresh_btn)

    def _render_embed(self) -> discord.Embed:
        entries = self.cog.blacklist_service.get_entries(self.guild_id)
        embed = discord.Embed(
            title="🛡️ 伺服器對話紀錄黑名單 (Blacklist Manager)",
            description=(
                "被列入黑名單的成員、機器人或名稱，**絕不會**被寫入對話紀錄 (`temp_history.json`)，"
                "也不會被統整進長期記憶 (`memory.md`)。\n\n"
                "**操作方式**：\n"
                "• 使用上方下拉選單選取成員/機器人加入\n"
                "• 使用下方下拉選單選取項目移出\n"
                "• 或使用指令 `/blacklist add <名稱或ID>`"
            ),
            color=discord.Color.dark_red() if entries else discord.Color.blue()
        )

        if entries:
            lines = []
            for idx, item in enumerate(entries, start=1):
                item_id = item.get("id")
                name = item.get("name")
                id_str = f" (`{item_id}`)" if item_id else " `[名稱比對]`"
                lines.append(f"`{idx}.` **{name}**{id_str} — {item.get('added_at', '')}")
            embed.add_field(name=f"現有黑名單項目 ({len(entries)})", value="\n".join(lines[:20]), inline=False)
        else:
            embed.add_field(name="現有黑名單項目", value="*目前黑名單為空*", inline=False)

        return embed

    async def _on_user_select(self, interaction: discord.Interaction) -> None:
        user = interaction.data["values"][0] if interaction.data.get("values") else None
        # UserSelect returns resolved user or user id string
        if isinstance(user, str):
            # Resolve through interaction.guild or bot
            member = interaction.guild.get_member(int(user)) if interaction.guild else None
            user_id = int(user)
            user_name = member.display_name if member else str(user_id)
        else:
            user_id = user.id
            user_name = getattr(user, "display_name", user.name)

        self.cog.blacklist_service.add(self.guild_id, user_id, user_name)
        self._rebuild_components()
        await interaction.response.edit_message(embed=self._render_embed(), view=self)

    async def _on_remove_select(self, interaction: discord.Interaction) -> None:
        selected_val = interaction.data["values"][0] if interaction.data.get("values") else ""
        if selected_val:
            self.cog.blacklist_service.remove(self.guild_id, selected_val)
        self._rebuild_components()
        await interaction.response.edit_message(embed=self._render_embed(), view=self)

    async def _on_clear_click(self, interaction: discord.Interaction) -> None:
        self.cog.blacklist_service.clear(self.guild_id)
        self._rebuild_components()
        await interaction.response.edit_message(embed=self._render_embed(), view=self)

    async def _on_refresh_click(self, interaction: discord.Interaction) -> None:
        self._rebuild_components()
        await interaction.response.edit_message(embed=self._render_embed(), view=self)


class BlacklistCog(commands.GroupCog, group_name="blacklist"):
    """Cog for managing conversational history and memory blacklists."""

    def __init__(self, bot: commands.Bot, blacklist_service: BlacklistService) -> None:
        self.bot = bot
        self.blacklist_service = blacklist_service

    @app_commands.command(name="menu", description="開啟黑名單下拉選單管理面板 (Open Interactive Blacklist Menu)")
    async def menu(self, interaction: discord.Interaction) -> None:
        guild_id = interaction.guild_id or (interaction.guild.id if interaction.guild else 0)
        view = BlacklistView(self, guild_id)
        await interaction.response.send_message(embed=view._render_embed(), view=view, ephemeral=False)

    @app_commands.command(name="add", description="將成員、機器人或關鍵字加入黑名單 (Add User, Bot, or Name to Blacklist)")
    @app_commands.describe(target="成員、機器人、ID 或名稱關鍵字 (例如 Sky:CoTL 或 @Bot)")
    async def add(self, interaction: discord.Interaction, target: str) -> None:
        guild_id = interaction.guild_id or (interaction.guild.id if interaction.guild else 0)
        # Check if user mentioned or entered ID
        clean_target = target.strip().lstrip("<@!").rstrip(">")
        entry = self.blacklist_service.add(guild_id, clean_target)
        id_info = f" (`{entry.get('id')}`)" if entry.get("id") else ""
        await interaction.response.send_message(
            f"✅ 已將 **{entry.get('name')}**{id_info} 加入黑名單。該對象的訊息將不再被寫入對話紀錄與記憶。"
        )

    @app_commands.command(name="remove", description="從黑名單移除成員或名稱 (Remove from Blacklist)")
    @app_commands.describe(target="要移除的成員 ID 或名稱")
    async def remove(self, interaction: discord.Interaction, target: str) -> None:
        guild_id = interaction.guild_id or (interaction.guild.id if interaction.guild else 0)
        clean_target = target.strip().lstrip("<@!").rstrip(">")
        removed = self.blacklist_service.remove(guild_id, clean_target)
        if removed:
            await interaction.response.send_message(f"🗑️ 已從黑名單移除 `{target}`。")
        else:
            await interaction.response.send_message(f"⚠️ 在黑名單中找不到 `{target}`。", ephemeral=True)

    @app_commands.command(name="list", description="列出當前伺服器所有黑名單項目 (List Blacklisted Users/Bots)")
    async def list_blacklist(self, interaction: discord.Interaction) -> None:
        guild_id = interaction.guild_id or (interaction.guild.id if interaction.guild else 0)
        entries = self.blacklist_service.get_entries(guild_id)
        if not entries:
            await interaction.response.send_message("目前沒有任何成員或機器人被列入黑名單。")
            return

        lines = []
        for idx, item in enumerate(entries, start=1):
            item_id = item.get("id")
            name = item.get("name")
            id_str = f" (ID: `{item_id}`)" if item_id else " `[名稱比對]`"
            lines.append(f"`{idx}.` **{name}**{id_str} — Added: {item.get('added_at', '')}")

        embed = discord.Embed(
            title="🛡️ 伺服器對話紀錄黑名單",
            description="\n".join(lines),
            color=discord.Color.dark_red()
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="clear", description="清空伺服器對話紀錄黑名單 (Clear All Blacklist Entries)")
    async def clear(self, interaction: discord.Interaction) -> None:
        guild_id = interaction.guild_id or (interaction.guild.id if interaction.guild else 0)
        count = self.blacklist_service.clear(guild_id)
        await interaction.response.send_message(f"🧹 已清空黑名單（共移除 {count} 個項目）。")


async def setup(bot: commands.Bot) -> None:
    blacklist_service = getattr(bot, "blacklist_service", None)
    if not blacklist_service:
        blacklist_service = BlacklistService()
        bot.blacklist_service = blacklist_service
    await bot.add_cog(BlacklistCog(bot=bot, blacklist_service=blacklist_service))

