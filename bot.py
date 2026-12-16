"""Discord bot entrypoint with typed AIBot architecture, AI Provider Strategy, and Cog modularity.

This file initializes the bot, configures logging, loads environment settings,
registers modular cogs, and starts the bot.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import sys
import tempfile
from typing import Optional

try:
    import fcntl
except ImportError:  # Windows fallback
    fcntl = None  # type: ignore[assignment]

import discord
from discord.ext import commands

from utils.config import Settings, get_settings
from services.providers.factory import AIProviderFactory
from services.providers.base import BaseAIProvider
from services.voicevox import VoiceVoxService
from services.memory_service import MemoryService
from services.chat_history import ChatHistoryManager
from services.backup_service import BackupService
from services.blacklist_service import BlacklistService
from services.temp_media_service import TempMediaService
from services.reaction_trigger_service import ReactionTriggerService
from services.guild_settings_service import GuildSettingsService
from services.ai_responder import AIResponder
from services.voice_playback import VoicePlaybackService
from services.tools import (
    ToolRegistry,
    WebSearchTool,
    ImageSearchTool,
    ImageCrawlTool,
    FetchUrlTool,
    YouTubeTool,
    MemoryTool,
    ToolArtifactRepository,
    RecallTool,
    MidiAnalysisTool,
    MusicToMidiTool,
    MusicAnalysisTool,
    InspectImageTool,
    YouTubeDownloadTool,
    SendMediaTool,
    PythonInterpreterTool,
    VideoAnalysisTool,
)


def configure_logging() -> None:
    os.makedirs("logs", exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            logging.FileHandler("logs/bot.log", encoding="utf-8"),
            logging.StreamHandler()
        ]
    )


class AIBot(commands.Bot):
    """Custom Discord Bot subclass with strongly-typed service dependencies."""

    def __init__(
        self,
        settings: Settings,
        ai_provider: BaseAIProvider,
        voicevox_service: Optional[VoiceVoxService] = None,
        memory_service: Optional[MemoryService] = None,
        backup_service: Optional[BackupService] = None,
        *args,
        **kwargs
    ) -> None:
        super().__init__(*args, **kwargs)
        self.settings = settings
        self.ai_provider = ai_provider
        self.voicevox_service = voicevox_service
        self.memory_service = memory_service
        self.backup_service = backup_service

        # Initialized in main() before extension loading
        self.ai_responder: Optional[AIResponder] = None
        self.playback_service: Optional[VoicePlaybackService] = None
        self.tool_registry: Optional[ToolRegistry] = None
        self.artifact_repository: Optional[ToolArtifactRepository] = None
        self.blacklist_service: Optional[BlacklistService] = None
        self.temp_media_service: Optional[TempMediaService] = None
        self.guild_settings_service: Optional[GuildSettingsService] = None

        # Compatibility aliases for legacy cog access
        self._settings = settings
        self.gemini_service = ai_provider

    async def load_modular_extensions(self) -> None:
        """Load all decomposed modular cogs."""
        logger = logging.getLogger(__name__)
        extensions = [
            "cogs.chat_cog",
            "cogs.voice_cog",
            "cogs.voicevox_cog",
            "cogs.memory_cog",
            "cogs.settings_cog",
            "cogs.tools_cog",
            "cogs.reaction_cog",
            "cogs.blacklist_cog",
            "cogs.music_cog",
        ]
        for ext in extensions:
            try:
                await self.load_extension(ext)
                logger.info("Loaded extension: %s", ext)
            except Exception as exc:
                logger.exception("Failed to load extension %s: %s", ext, exc)


intents = discord.Intents.default()
intents.message_content = True


async def on_ready_handler(bot: AIBot) -> None:
    logger = logging.getLogger(__name__)
    logger.info("Logged in as %s", bot.user)
    settings = bot.settings
    USE_GUILD_SYNC = settings.use_guild_sync
    DEV_GUILD_ID = settings.default_guild_id

    try:
        if USE_GUILD_SYNC and DEV_GUILD_ID:
            in_guild = any(g.id == DEV_GUILD_ID for g in bot.guilds)
            if in_guild:
                guild_obj = discord.Object(id=DEV_GUILD_ID)
                bot.tree.copy_global_to(guild=guild_obj)
                await bot.tree.sync(guild=guild_obj)
                logger.info("Slash commands synced instantly to test guild %s", DEV_GUILD_ID)
            else:
                logger.warning("Test guild %s not found. Falling back to global sync.", DEV_GUILD_ID)
                await bot.tree.sync()
                logger.info("Global slash commands synced (may take up to 1 hour)")
        else:
            await bot.tree.sync()
            logger.info("Global slash commands synced (may take up to 1 hour)")
    except Exception as sync_error:
        logger.exception("Failed to sync app commands: %s", sync_error)

    current_cmds = await bot.tree.fetch_commands()
    print("All commands:")
    for cmd in current_cmds:
        print(f"\t{cmd}")


def acquire_instance_lock(token: str):
    """Acquire an OS-level exclusive lock per bot token to prevent duplicate instances."""
    if fcntl is None or not token:
        return None
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]
    lock_path = os.path.join(tempfile.gettempdir(), f"discord_ai_bot_{token_hash}.lock")
    lock_file = open(lock_path, "a+", encoding="utf-8")
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock_file.seek(0)
        existing_pid = lock_file.read().strip() or "unknown"
        lock_file.close()
        logging.error(
            "Duplicate bot instance detected for this token (already running PID=%s, lock=%s). "
            "Exiting to prevent duplicate responses and double token usage.",
            existing_pid,
            lock_path,
        )
        sys.exit(1)

    lock_file.seek(0)
    lock_file.truncate()
    lock_file.write(str(os.getpid()))
    lock_file.flush()
    logging.info("Acquired single-instance lock: %s (PID=%d)", lock_path, os.getpid())
    return lock_file


async def main() -> None:
    configure_logging()
    settings = get_settings()
    lock_file = acquire_instance_lock(settings.discord_bot_token)

    # 1. Instantiate AI Provider using Provider Factory (default: 'gemini')
    ai_provider = AIProviderFactory.create(
        settings.ai_provider_name or "gemini",
        api_key=settings.google_api_key,
        model_text=settings.ai_model or settings.gemini_model or "gemini-3.1-flash-lite",
        system_prompt=settings.system_prompt,
        max_len=settings.discord_max_message_len,
        temperature=settings.ai_temperature,
        video_model_text=settings.video_analysis_model,
        max_output_tokens=settings.ai_max_output_tokens,
    )

    # 2. Instantiate VoiceVox Service
    voicevox_service = VoiceVoxService(
        base_url=settings.voicevox_host,
        default_speaker=settings.voicevox_speaker,
        voicevox_config=settings.voicevox_config
    )

    # 3. Instantiate Domain Services
    memory_service = MemoryService(
        base_dir=settings.memory_dir,
        update_interval=settings.memory_update_interval,
        max_words=settings.memory_max_words,
        max_chars=settings.memory_max_chars,
        enable_rag=settings.enable_memory_rag,
        embedding_model=settings.embedding_model,
    )
    history_manager = ChatHistoryManager(
        latest_n=settings.latest_n_history,
        storage_dir=settings.memory_dir
    )
    backup_service = BackupService(base_dir=settings.backup_dir)
    blacklist_service = BlacklistService(storage_dir=settings.memory_dir)
    temp_media_service = TempMediaService(
        base_dir=settings.memory_dir,
        max_images=settings.max_temp_images,
    )
    guild_settings_service = GuildSettingsService(
        base_dir=settings.memory_dir,
        defaults={
            "reaction_triggers_enabled": settings.enable_reaction_triggers,
            "emoji_mimic_enabled": settings.enable_emoji_mimic,
        },
    )
    reaction_trigger_service = ReactionTriggerService(
        base_dir=settings.memory_dir,
        guild_settings=guild_settings_service,
        default_enabled=settings.enable_reaction_triggers,
    )

    # 4. Construct Bot instance
    bot = AIBot(
        settings=settings,
        ai_provider=ai_provider,
        voicevox_service=voicevox_service,
        memory_service=memory_service,
        backup_service=backup_service,
        command_prefix="!",
        intents=intents
    )

    # 5. Initialize Tool Registry, Artifact Repository & Tools
    artifact_repository = ToolArtifactRepository(base_dir=settings.memory_dir)
    tool_registry = ToolRegistry(artifact_repository=artifact_repository)
    tool_registry.register(WebSearchTool())
    image_search_tool = ImageSearchTool(artifact_repository=artifact_repository)
    tool_registry.register(image_search_tool)
    tool_registry.register(ImageCrawlTool(artifact_repository=artifact_repository, image_search_tool=image_search_tool))
    tool_registry.register(FetchUrlTool(artifact_repository=artifact_repository))
    yt_tool = YouTubeTool(artifact_repository=artifact_repository)
    tool_registry.register(yt_tool)
    tool_registry.register(
        VideoAnalysisTool(
            ai_provider=ai_provider,
            artifact_repository=artifact_repository,
            temp_media_service=temp_media_service,
            youtube_tool=yt_tool,
        )
    )
    tool_registry.register(MemoryTool(memory_service=memory_service))
    tool_registry.register(RecallTool(artifact_repository=artifact_repository))
    midi_analysis_tool = MidiAnalysisTool(
        api_url=settings.midi_analyzer_api_url,
        timeout=settings.midi_analyzer_timeout,
        artifact_repository=artifact_repository,
        temp_media_service=temp_media_service,
    )
    tool_registry.register(midi_analysis_tool)

    music_to_midi_tool = MusicToMidiTool(
        api_url=settings.audiomidi_api_url,
        timeout=settings.audiomidi_timeout,
        artifact_repository=artifact_repository,
        temp_media_service=temp_media_service,
    )
    tool_registry.register(music_to_midi_tool)

    music_analysis_tool = MusicAnalysisTool(
        music_to_midi_tool=music_to_midi_tool,
        midi_analysis_tool=midi_analysis_tool,
        artifact_repository=artifact_repository,
        ai_provider=ai_provider,
    )
    tool_registry.register(music_analysis_tool)

    inspect_image_tool = InspectImageTool(
        ai_provider=ai_provider,
        temp_media_service=temp_media_service,
        artifact_repository=artifact_repository,
    )
    tool_registry.register(inspect_image_tool)

    youtube_download_tool = YouTubeDownloadTool(
        api_url=settings.audiomidi_api_url,
        timeout=settings.audiomidi_timeout,
        artifact_repository=artifact_repository,
    )
    tool_registry.register(youtube_download_tool)

    send_media_tool = SendMediaTool(temp_media_service=temp_media_service)
    tool_registry.register(send_media_tool)

    python_interpreter_tool = PythonInterpreterTool(
        base_dir=settings.memory_dir,
        temp_media_service=temp_media_service,
    )
    tool_registry.register(python_interpreter_tool)

    # 6. Wire Composite Services
    ai_responder = AIResponder(
        ai_provider=ai_provider,
        history_manager=history_manager,
        bot=bot,
        memory_service=memory_service,
        tool_registry=tool_registry,
        temp_media_service=temp_media_service,
        guild_settings=guild_settings_service,
    )
    playback_service = VoicePlaybackService(
        bot=bot,
        voicevox_service=voicevox_service,
        backup_service=backup_service,
        max_len=settings.discord_max_message_len,
        guild_settings=guild_settings_service,
    )

    bot.ai_responder = ai_responder
    bot.playback_service = playback_service
    bot.tool_registry = tool_registry
    bot.artifact_repository = artifact_repository
    bot.temp_media_service = temp_media_service
    bot.guild_settings_service = guild_settings_service
    bot.reaction_trigger_service = reaction_trigger_service
    bot.blacklist_service = blacklist_service
    bot.ai_provider = ai_provider
    bot.history_manager = history_manager

    @bot.event
    async def on_ready() -> None:
        await on_ready_handler(bot)

    @bot.command(name="reload")
    async def reload_cmd(ctx: commands.Context, extension: str = "all") -> None:
        """Hot-reload one or all cogs along with underlying services and utils."""
        import importlib
        import sys

        # 1. Reload underlying domain services & utils modules
        for mod_name in list(sys.modules.keys()):
            if mod_name.startswith(("services.", "utils.")):
                try:
                    importlib.reload(sys.modules[mod_name])
                except Exception as mod_exc:
                    logging.warning("Failed to reload %s: %s", mod_name, mod_exc)

        # 2. Update __class__ prototype of live bot service instances
        from services.memory_service import MemoryService
        from services.ai_responder import AIResponder
        from services.voice_playback import VoicePlaybackService
        from services.guild_settings_service import GuildSettingsService
        from services.reaction_trigger_service import ReactionTriggerService
        if bot.memory_service:
            bot.memory_service.__class__ = MemoryService
        if bot.ai_responder:
            bot.ai_responder.__class__ = AIResponder
        if bot.playback_service:
            bot.playback_service.__class__ = VoicePlaybackService
        if getattr(bot, "guild_settings_service", None):
            bot.guild_settings_service.__class__ = GuildSettingsService
            bot.guild_settings_service.invalidate_cache()
        if getattr(bot, "reaction_trigger_service", None):
            bot.reaction_trigger_service.__class__ = ReactionTriggerService

        # 3. Reload cogs
        all_exts = [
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
        target_exts = all_exts if extension.lower() in ("all", "") else [extension]
        reloaded = []
        errors = []
        for ext in target_exts:
            try:
                await bot.reload_extension(f"cogs.{ext}")
                reloaded.append(ext)
                logging.info("ReLoaded %s done.", ext)
            except Exception as exc:
                errors.append(f"{ext}: {exc}")
                logging.exception("Failed to reload %s", ext)

        result_msg = f"🔄 **Reloaded ({len(reloaded)}/{len(target_exts)})**: `{', '.join(reloaded)}`"
        if errors:
            result_msg += "\n⚠️ **Errors**:\n" + "\n".join(f"- `{e}`" for e in errors)
        await ctx.send(result_msg)

    try:
        async with bot:
            await bot.load_modular_extensions()
            await bot.start(settings.discord_bot_token)
    finally:
        if lock_file is not None:
            try:
                lock_file.close()
            except Exception:
                pass


if __name__ == "__main__":
    asyncio.run(main())
