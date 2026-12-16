from __future__ import annotations

import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from services.ai_responder import AIResponder
from services.voicevox import VoiceVoxService
from services.voice_playback import VoicePlaybackService
from services.providers.gemini_provider import GeminiProvider
from utils.discord_context import GuildContext, require_service

logger = logging.getLogger(__name__)


class SettingsCog(commands.Cog, name="Settings"):
    """Cog for managing AI models, persona prompts, history window, and session toggles."""

    def __init__(
        self,
        bot: commands.Bot,
        responder: AIResponder,
        playback_service: VoicePlaybackService,
        voicevox_service: Optional[VoiceVoxService] = None
    ) -> None:
        self.bot = bot
        self.responder = responder
        self.playback_service = playback_service
        self.voicevox_service = voicevox_service
        self.listen_all_messages = False
        self.mention_user = True

    def _get_guild_settings(self):
        from services.guild_settings_service import resolve_guild_settings
        return resolve_guild_settings(None, self.bot)

    @app_commands.command(
        name="change_system_prompt",
        description="Change the AI system prompt/persona for this server.",
    )
    async def change_system_prompt(self, interaction: discord.Interaction, prompt: str) -> None:
        await interaction.response.defer(thinking=True, ephemeral=False)
        ctx = GuildContext.from_interaction(interaction)
        gs = self._get_guild_settings()
        if gs is not None and ctx.id:
            gs.set(ctx.id, "system_prompt", prompt)
            await interaction.followup.send(f"System prompt updated for **{ctx.name}** (saved to `settings.json`):\n`{prompt}`")
        else:
            self.responder.ai_provider.system_prompt = prompt
            await interaction.followup.send(f"System prompt updated:\n`{prompt}`")

    @app_commands.command(
        name="reset_system_prompt",
        description="Reset this server's AI system prompt/persona to the default value.",
    )
    async def reset_system_prompt(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True, ephemeral=False)
        ctx = GuildContext.from_interaction(interaction)
        gs = self._get_guild_settings()
        if gs is not None and ctx.id:
            gs.set(ctx.id, "system_prompt", None)
            await interaction.followup.send(f"System prompt for **{ctx.name}** reset to default.")
        else:
            settings = getattr(self.bot, "_settings", None)
            default_prompt = settings.system_prompt if settings else ""
            self.responder.ai_provider.system_prompt = default_prompt
            await interaction.followup.send("System prompt reset to default.")

    @app_commands.command(
        name="change_temperature",
        description="Change AI sampling temperature for this server (0.0 to 2.0).",
    )
    @app_commands.describe(temperature="Sampling temperature, e.g. 0.0 (deterministic/strict) or 0.7 (creative).")
    async def change_temperature(self, interaction: discord.Interaction, temperature: float) -> None:
        await interaction.response.defer(thinking=True, ephemeral=False)
        ctx = GuildContext.from_interaction(interaction)
        clamped = max(0.0, min(float(temperature), 2.0))
        gs = self._get_guild_settings()
        if gs is not None and ctx.id:
            gs.set(ctx.id, "ai_temperature", clamped)
        else:
            self.responder.ai_provider.temperature = clamped
        await interaction.followup.send(
            f"🌡️ AI Temperature for **{ctx.name}** updated to **`{clamped:.2f}`**.\n"
            f"- `0.00` ~ `0.10`: Deterministic, strict fact-checking, zero hallucination.\n"
            f"- `0.70` ~ `1.00`: Creative, varied responses."
        )

    @app_commands.command(
        name="show_temperature",
        description="Display current AI sampling temperature for this server.",
    )
    async def show_temperature(self, interaction: discord.Interaction) -> None:
        ctx = GuildContext.from_interaction(interaction)
        gs = self._get_guild_settings()
        default_temp = getattr(self.responder.ai_provider, "temperature", 0.0)
        temp = float(gs.get(ctx.id, "ai_temperature", default_temp)) if (gs is not None and ctx.id) else default_temp
        await interaction.response.send_message(
            f"🌡️ Current AI Temperature for **{ctx.name}**: **`{temp:.2f}`**",
            ephemeral=True
        )

    @app_commands.command(
        name="change_model",
        description="Change the active AI model for this server.",
    )
    @app_commands.describe(model="Select an AI model to use.")
    @app_commands.choices(
        model=[
            app_commands.Choice(name=label, value=value)
            for label, value in GeminiProvider.list_available_models()
        ]
    )
    async def change_model(
        self,
        interaction: discord.Interaction,
        model: app_commands.Choice[str]
    ) -> None:
        await interaction.response.defer(thinking=True, ephemeral=False)
        ctx = GuildContext.from_interaction(interaction)
        gs = self._get_guild_settings()
        if gs is not None and ctx.id:
            gs.set(ctx.id, "ai_model", model.value)
        else:
            self.responder.ai_provider.model_name = model.value
        await interaction.followup.send(f"AI model for **{ctx.name}** changed to **{model.name}** (`{model.value}`).")

    @app_commands.command(
        name="change_gemini_model",
        description="Change the active Gemini/Gemma model (alias for /change_model).",
    )
    @app_commands.describe(model="Select a Gemini/Gemma model to use.")
    @app_commands.choices(
        model=[
            app_commands.Choice(name=label, value=value)
            for label, value in GeminiProvider.list_available_models()
        ]
    )
    async def change_gemini_model(
        self,
        interaction: discord.Interaction,
        model: app_commands.Choice[str]
    ) -> None:
        await self.change_model(interaction, model)

    @app_commands.command(
        name="set_history_length",
        description="Set how many recent messages to remember for this server (1 to 50).",
    )
    async def set_history_length(self, interaction: discord.Interaction, length: int) -> None:
        await interaction.response.defer(thinking=True, ephemeral=False)
        ctx = GuildContext.from_interaction(interaction)
        if 1 <= length <= 50:
            gs = self._get_guild_settings()
            if gs is not None and ctx.id:
                gs.set(ctx.id, "history_length", length)
            else:
                self.responder.history_manager.latest_n = length
            await interaction.followup.send(f"History length for **{ctx.name}** set to **{length}**.")
        else:
            await interaction.followup.send("Please provide a number between 1 and 50.")

    @app_commands.command(
        name="clear_history",
        description="Clear conversation history and delete temp_history.json for this server.",
    )
    async def clear_history(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True, ephemeral=False)
        ctx = GuildContext.from_interaction(interaction)
        self.responder.history_manager.clear_history(ctx.id)
        await interaction.followup.send("🧹 Conversation history and temporary session cache (`temp_history.json`) cleared.")

    @app_commands.command(
        name="show_history",
        description="Display recent conversation history stored in temp_history.json.",
    )
    async def show_history(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True, ephemeral=True)
        ctx = GuildContext.from_interaction(interaction)
        history = self.responder.history_manager.get_latest_history(ctx.id)
        if not history:
            await interaction.followup.send("No conversation history stored for this server yet.", ephemeral=True)
            return

        lines = [f"📜 **Recent Conversation History for {ctx.name} ({len(history)} messages)**:\n"]
        for item in history[-10:]:
            role = "🧑 User" if item.get("role") == "user" else "🤖 AI"
            content = item.get("content", "")
            if len(content) > 120:
                content = content[:120] + "..."
            lines.append(f"**{role}**: {content}")

        msg = "\n".join(lines)
        if len(msg) > 1900:
            msg = msg[:1900] + "..."
        await interaction.followup.send(msg, ephemeral=True)

    @app_commands.command(
        name="reset_all",
        description="Reset this server's history, settings.json overrides, prompt, and VoiceVox speaker to defaults.",
    )
    async def reset_all(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True, ephemeral=False)
        ctx = GuildContext.from_interaction(interaction)
        self.responder.history_manager.clear_history(ctx.id)

        gs = self._get_guild_settings()
        if gs is not None and ctx.id:
            gs.reset(ctx.id)
        else:
            settings = getattr(self.bot, "_settings", None)
            if settings:
                self.responder.ai_provider.system_prompt = settings.system_prompt or ""
                if self.voicevox_service:
                    self.voicevox_service.default_speaker = settings.voicevox_speaker
                    self.voicevox_service.voicevox_config.reset_to_default()

        await interaction.followup.send(
            f"🔄 All per-server configurations (`settings.json`) and temporary history for **{ctx.name}** have been reset to defaults."
        )

    @app_commands.command(name="toggle_mention", description="Toggle whether AI mentions the user in replies for this server.")
    async def toggle_mention(self, interaction: discord.Interaction) -> None:
        ctx = GuildContext.from_interaction(interaction)
        gs = self._get_guild_settings()
        if gs is not None and ctx.id:
            new_val = gs.toggle(ctx.id, "mention_user", fallback=self.mention_user)
        else:
            self.mention_user = not self.mention_user
            new_val = self.mention_user
        status = "mention users" if new_val else "not mention users"
        await interaction.response.send_message(f"AI in **{ctx.name}** will now **{status}** in replies.")

    @app_commands.command(name="toggle_listen", description="Toggle AI to listen to all messages or only mentions for this server.")
    async def toggle_listen(self, interaction: discord.Interaction) -> None:
        ctx = GuildContext.from_interaction(interaction)
        gs = self._get_guild_settings()
        if gs is not None and ctx.id:
            new_val = gs.toggle(ctx.id, "listen_all_messages", fallback=self.listen_all_messages)
        else:
            self.listen_all_messages = not self.listen_all_messages
            new_val = self.listen_all_messages
        status = "all messages" if new_val else "only mentions"
        await interaction.response.send_message(f"AI in **{ctx.name}** will now listen to **{status}**.")

    @app_commands.command(name="toggle_backup_audio", description="Toggle whether AI saves generated audio files for this server.")
    async def toggle_backup_audio(self, interaction: discord.Interaction) -> None:
        ctx = GuildContext.from_interaction(interaction)
        gs = self._get_guild_settings()
        if gs is not None and ctx.id:
            new_val = gs.toggle(ctx.id, "backup_audio", fallback=self.playback_service.backup_audio)
        else:
            self.playback_service.backup_audio = not self.playback_service.backup_audio
            new_val = self.playback_service.backup_audio
        status = "enabled" if new_val else "disabled"
        await interaction.response.send_message(f"Audio backup for **{ctx.name}** is now **{status}**.")

    @app_commands.command(name="toggle_backup_text", description="Toggle whether AI saves generated text files for this server.")
    async def toggle_backup_text(self, interaction: discord.Interaction) -> None:
        ctx = GuildContext.from_interaction(interaction)
        gs = self._get_guild_settings()
        if gs is not None and ctx.id:
            new_val = gs.toggle(ctx.id, "backup_text", fallback=self.playback_service.backup_text)
        else:
            self.playback_service.backup_text = not self.playback_service.backup_text
            new_val = self.playback_service.backup_text
        status = "enabled" if new_val else "disabled"
        await interaction.response.send_message(f"Text backup for **{ctx.name}** is now **{status}**.")

    @app_commands.command(name="guild_settings", description="Show all active per-server settings (settings.json) for this server.")
    async def guild_settings_command(self, interaction: discord.Interaction) -> None:
        ctx = GuildContext.from_interaction(interaction)
        gs = self._get_guild_settings()
        if gs is None:
            await interaction.response.send_message("⚠️ GuildSettingsService is not initialized.", ephemeral=True)
            return

        effective = gs.get_all(ctx.id)
        overrides = gs.get_overrides(ctx.id)
        trigger_svc = getattr(self.bot, "reaction_trigger_service", None)
        rt_enabled = trigger_svc.is_enabled(ctx.id) if trigger_svc else bool(effective.get("reaction_triggers_enabled", False))

        def _tag(k: str) -> str:
            return " *(自訂)*" if k in overrides else " *(預設)*"

        def _fmt_bool(v: bool) -> str:
            return "🟢 ON" if v else "🔴 OFF"

        active_model = effective.get("ai_model") or self.responder.ai_provider.model_name
        active_temp = effective.get("ai_temperature") if effective.get("ai_temperature") is not None else self.responder.ai_provider.temperature
        active_hist = effective.get("history_length") or self.responder.history_manager.latest_n
        active_spk = effective.get("voicevox_speaker") or (self.voicevox_service.default_speaker if self.voicevox_service else "N/A")
        prompt_status = "自訂 Prompt" if "system_prompt" in overrides else "預設檔案"

        lines = [
            f"⚙️ **伺服器獨立設定：`{ctx.name}`** (`storage/memory/{ctx.id}/settings.json`)",
            f"- **關鍵字表情反應 (`reaction_triggers_enabled`)**：{_fmt_bool(rt_enabled)}{_tag('reaction_triggers_enabled')}",
            f"- **LLM 表情模仿 (`emoji_mimic_enabled`)**：{_fmt_bool(bool(effective.get('emoji_mimic_enabled', False)))}{_tag('emoji_mimic_enabled')}",
            f"- **伺服器記憶注入 (`use_server_memory`)**：{_fmt_bool(bool(effective.get('use_server_memory', True)))}{_tag('use_server_memory')}",
            f"- **監聽所有訊息 (`listen_all_messages`)**：{_fmt_bool(bool(effective.get('listen_all_messages', False)))}{_tag('listen_all_messages')}",
            f"- **回覆 @提及 (`mention_user`)**：{_fmt_bool(bool(effective.get('mention_user', True)))}{_tag('mention_user')}",
            f"- **文字／音訊備份**：Text {_fmt_bool(bool(effective.get('backup_text', True)))} | Audio {_fmt_bool(bool(effective.get('backup_audio', True)))}",
            f"- **AI 模型 (`ai_model`)**：`{active_model}`{_tag('ai_model')}",
            f"- **溫度 (`ai_temperature`)**：`{float(active_temp):.2f}`{_tag('ai_temperature')}",
            f"- **對話歷史長度 (`history_length`)**：`{active_hist}`{_tag('history_length')}",
            f"- **系統人設 (`system_prompt`)**：{prompt_status}",
            f"- **VOICEVOX 角色 (`voicevox_speaker`)**：`{active_spk}`{_tag('voicevox_speaker')}",
        ]
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    @app_commands.command(
        name="reload",
        description="Hot-reload one or all Cogs and underlying services without restarting the bot.",
    )
    @app_commands.describe(
        extension="Select Cog to reload, or 'all'",
        sync_tree="Whether to re-sync slash commands with Discord"
    )
    @app_commands.choices(
        extension=[
            app_commands.Choice(name="All Cogs & Services", value="all"),
            app_commands.Choice(name="Chat Cog (cogs.chat_cog)", value="chat_cog"),
            app_commands.Choice(name="Memory Cog (cogs.memory_cog)", value="memory_cog"),
            app_commands.Choice(name="Voice Cog (cogs.voice_cog)", value="voice_cog"),
            app_commands.Choice(name="VoiceVox Cog (cogs.voicevox_cog)", value="voicevox_cog"),
            app_commands.Choice(name="Settings Cog (cogs.settings_cog)", value="settings_cog"),
            app_commands.Choice(name="Tools Cog (cogs.tools_cog)", value="tools_cog"),
        ]
    )
    async def reload_command(
        self,
        interaction: discord.Interaction,
        extension: Optional[app_commands.Choice[str]] = None,
        sync_tree: bool = False
    ) -> None:
        await interaction.response.defer(thinking=True, ephemeral=True)
        target = extension.value if extension else "all"

        import importlib
        import sys

        # 1. Reload underlying domain services & utils modules
        for mod_name in list(sys.modules.keys()):
            if mod_name.startswith(("services.", "utils.")):
                try:
                    importlib.reload(sys.modules[mod_name])
                except Exception as mod_exc:
                    logger.warning("Failed to reload %s: %s", mod_name, mod_exc)

        # 2. Update __class__ prototype of live bot service instances
        from services.memory_service import MemoryService
        from services.ai_responder import AIResponder
        from services.voice_playback import VoicePlaybackService
        from services.guild_settings_service import GuildSettingsService
        from services.reaction_trigger_service import ReactionTriggerService
        if getattr(self.bot, "memory_service", None):
            self.bot.memory_service.__class__ = MemoryService
        if getattr(self.bot, "ai_responder", None):
            self.bot.ai_responder.__class__ = AIResponder
        if getattr(self.bot, "playback_service", None):
            self.bot.playback_service.__class__ = VoicePlaybackService
        if getattr(self.bot, "guild_settings_service", None):
            self.bot.guild_settings_service.__class__ = GuildSettingsService
            self.bot.guild_settings_service.invalidate_cache()
        if getattr(self.bot, "reaction_trigger_service", None):
            self.bot.reaction_trigger_service.__class__ = ReactionTriggerService

        all_cogs = [
            "chat_cog",
            "voice_cog",
            "voicevox_cog",
            "memory_cog",
            "settings_cog",
            "tools_cog",
            "reaction_cog",
            "blacklist_cog",
            "music_cog",
        ]
        to_reload = all_cogs if target == "all" else [target]
        reloaded = []
        errors = []

        for cog_name in to_reload:
            try:
                await self.bot.reload_extension(f"cogs.{cog_name}")
                reloaded.append(cog_name)
            except Exception as exc:
                errors.append(f"{cog_name}: {exc}")
                logger.exception("Failed to reload cog %s", cog_name)

        sync_status = ""
        if sync_tree:
            try:
                settings = getattr(self.bot, "settings", None)
                if settings and settings.use_guild_sync and settings.default_guild_id:
                    guild_obj = discord.Object(id=settings.default_guild_id)
                    self.bot.tree.copy_global_to(guild=guild_obj)
                    await self.bot.tree.sync(guild=guild_obj)
                    sync_status = f"\n✨ Slash command tree synced to guild `{settings.default_guild_id}`."
                else:
                    await self.bot.tree.sync()
                    sync_status = "\n✨ Global slash command tree synced."
            except Exception as exc:
                sync_status = f"\n⚠️ Failed to sync command tree: {exc}"

        msg = f"🔄 **Hot-Reloaded ({len(reloaded)}/{len(to_reload)})**: `{', '.join(reloaded)}`{sync_status}"
        if errors:
            msg += "\n⚠️ **Errors**:\n" + "\n".join(f"- `{e}`" for e in errors)

        await interaction.followup.send(msg, ephemeral=True)

    @app_commands.command(
        name="help",
        description="顯示所有可用斜線指令與完整功能說明（繁體中文清單）。"
    )
    async def help_command(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="📖 Discord AI 智慧助理機器人 - 完整指令清單",
            description="本伺服器所有可用的斜線指令分類整理如下：",
            color=0x4A90E2
        )
        embed.add_field(
            name="🤖 AI 對話與多模態",
            value=(
                "• `/q <內容>` - 詢問 AI 任何問題（依據需求自動調用工具）\n"
                "• `/ask <內容>` - `/q` 之別名指令\n"
                "• `/voice <內容>` - 提問並由 VOICEVOX 生成語音直接回覆\n"
                "• `/imginfo <圖片> [補充說明]` - 上傳圖片交由 AI Vision 進行多模態視覺分析\n"
                "• `/fix_grammar <文字>` - 潤飾語法、修正錯別字並提供繁體中文/日文/英文修正建議"
            ),
            inline=False
        )
        embed.add_field(
            name="🎵 音樂轉譜、樂理分析與媒體下載",
            value=(
                "• `/music_to_midi <網址/檔案> [模型等級]` - 將音訊或 YouTube 轉為對齊拍格之 Quantized MIDI\n"
                "• `/music_analysis <網址/檔案> [側重點]` - 音訊/YouTube 轉譜至 MIDI 並進行 OmniLLM-Muse 樂理分析\n"
                "• `/youtube_download <網址> [格式] [品質]` - 下載高品質 MP3 音訊 (320k) 或 MP4 影片 (1080p/720p)\n"
                "• `/midi_analysis <檔案> [分析焦點]` - 上傳 MIDI 分析和弦進行與調性（亦支援對話中「再分析一次」自動載入快取）"
            ),
            inline=False
        )
        embed.add_field(
            name="🌐 網路檢索、圖片搜尋與近期視覺記憶",
            value=(
                "• `/search <查詢詞>` - DuckDuckGo 即時聯網搜尋與重點整理並標註來源\n"
                "• `/browse <網址> [提問]` - 擷取網頁全文並進行深度閱讀與分析\n"
                "• `/youtube <網址>` - 擷取演講、訪談影片之逐字稿與章節重點摘要\n"
                "• `/image_search <關鍵字> [數量]` - 搜尋繪畫人體骨架、角色與構圖參考圖\n"
                "• `/crawl_images <網址> [上限]` - 爬取網頁中實際嵌入之高解析度圖檔\n"
                "• `/recall [查詢詞] [key]` - 檢索伺服器歷史工具執行紀錄與完整輸出\n"
                "• `/tool_artifacts [筆數]` - 瀏覽近期外部工具執行記錄清單\n"
                "• 💡 **近期圖片記憶**：頻道發送之圖片會自動暫存近期 10 張，可隨時在對話中詢問「剛才那張圖片是什麼」"
            ),
            inline=False
        )
        embed.add_field(
            name="🛡️ 忽略黑名單管理",
            value=(
                "• `/blacklist add <使用者/ID/名稱關鍵字>` - 新增至忽略名單（不記錄對話、不回覆）\n"
                "• `/blacklist remove <使用者/ID/關鍵字>` - 從黑名單中移除\n"
                "• `/blacklist list` - 檢視本伺服器之黑名單成員與關鍵字\n"
                "• `/blacklist clear` - 清空本伺服器黑名單"
            ),
            inline=False
        )
        embed.add_field(
            name="🔊 語音頻道與 VOICEVOX TTS 設定",
            value=(
                "• `/voice_channel_join [頻道]` - 機器人加入你所在的語音頻道\n"
                "• `/voice_channel_exit` - 機器人退出語音頻道\n"
                "• `/change_speaker <編號>` - 更換 VOICEVOX 說話者 ID\n"
                "• `/reset_speaker` - 重設說話者為預設角色\n"
                "• `/change_speed_scale <速度>` - 調整說話語速\n"
                "• `/change_pitch_scale <音調>` - 調整聲音音高\n"
                "• `/change_intonation_scale <抑揚格>` - 調整聲調抑揚頓挫\n"
                "• `/change_volume_scale <音量>` - 調整語音音量\n"
                "• `/show_config` - 查看當前 VOICEVOX 聲音設定\n"
                "• `/reset_config` - 還原 VOICEVOX 所有設定為預設值"
            ),
            inline=False
        )
        embed.add_field(
            name="🧠 伺服器長期記憶 (Server Memory)",
            value=(
                "• `/memory show` - 檢視伺服器專屬長期記憶筆記 (memory.md)\n"
                "• `/memory add <備忘事實>` - 手動新增事項至伺服器長期記憶\n"
                "• `/memory clear` - 清空並重設長期記憶\n"
                "• `/memory update` - 立即將近期 10 則對話精簡濃縮進記憶筆記\n"
                "• `/toggle_memory` - 開啟或關閉長期記憶注入功能"
            ),
            inline=False
        )
        embed.add_field(
            name="⚙️ 機器人與工作階段設定",
            value=(
                "• `/change_model <模型代號>` - 切換 AI 模型 (別名: `/change_gemini_model`)\n"
                "• `/change_temperature <溫度值>` - 調整生成隨機度 (0.0 嚴謹事實，1.0 奔放創意)\n"
                "• `/show_temperature` - 查看當前溫度值\n"
                "• `/change_system_prompt <人設提示詞>` - 即時修改 AI 角色設定與系統提示詞\n"
                "• `/reset_system_prompt` - 還原系統提示詞為預設人設檔案\n"
                "• `/set_history_length <長度>` - 設定短期對話輪數記憶長度\n"
                "• `/show_history` - 檢視當前伺服器短期記憶 (`temp_history.json`)\n"
                "• `/clear_history` - 清空對話記錄並刪除 `temp_history.json`\n"
                "• `/reset_all` - 同步重設短期歷史、角色人設與 VOICEVOX 設定\n"
                "• `/reload [模組] [同步樹]` - 熱重載 (Hot Reload) 模組並同步斜線指令\n"
                "• `/toggle_mention` - 切換回覆時是否 @提及使用者\n"
                "• `/toggle_listen` - 切換監聽模式（回覆所有訊息 vs 僅在被 @提及時回覆）\n"
                "• `/toggle_emoji_mimic` - 切換 AI 是否根據對話內容自律添加 Emoji 表情\n"
                "• `/toggle_backup_audio` - 切換語音檔案備份開關\n"
                "• `/toggle_backup_text` - 切換對話文字備份開關\n"
                "• `/guild_settings` - 查看此伺服器的所有獨立設定 (`settings.json`)\n"
                "• `/help` - 顯示本指令清單"
            ),
            inline=False
        )
        await interaction.response.send_message(embed=embed, ephemeral=False)


async def setup(bot: commands.Bot) -> None:
    responder = getattr(bot, "ai_responder", None)
    playback = getattr(bot, "playback_service", None)
    voicevox = getattr(bot, "voicevox_service", None)
    if responder and playback:
        await bot.add_cog(SettingsCog(
            bot=bot,
            responder=responder,
            playback_service=playback,
            voicevox_service=voicevox
        ))

