"""Configuration utilities for the Discord bot.

Loads environment variables and exposes a simple, typed accessor for required
and optional settings. This module should be imported before using services
that depend on these environment variables.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional
from services import voice_config
from services.voice_config import VoiceVoxConfig

from dotenv import load_dotenv


env_file = os.getenv("ENV_FILE", ".env")
load_dotenv(dotenv_path=env_file)


@dataclass(frozen=True)
class Settings:
    """Strongly-typed settings loaded from environment variables."""

    discord_bot_token: str
    google_api_key: str
    default_guild_id: Optional[int]
    use_guild_sync: Optional[bool]
    ai_model: Optional[str]
    system_prompt: Optional[str]
    voicevox_host: str
    voicevox_speaker: int
    voicevox_config: VoiceVoxConfig
    latest_n_history: int = 30
    backup_dir: str = "storage/backup"
    memory_dir: str = "storage/memory"
    memory_update_interval: int = 20
    ai_provider_name: str = "gemini"
    memory_max_words: int = 10000
    memory_max_chars: int = 200000
    discord_safe_send_len: int = 1800
    discord_preview_len: int = 1500
    discord_max_message_len: int = 1900
    enable_emoji_mimic: bool = False
    enable_reaction_triggers: bool = False
    ai_temperature: float = 0.0
    midi_analyzer_api_url: str = "http://127.0.0.1:11451"
    midi_analyzer_timeout: float = 300.0
    audiomidi_api_url: str = "http://127.0.0.1:19198"
    audiomidi_timeout: float = 300.0
    max_temp_images: int = 25
    enable_memory_rag: bool = True
    embedding_model: str = "models/gemini-embedding-2"
    data_analysis_model: str = "gemini-3.5-flash-lite"
    video_analysis_model: str = "gemini-3.5-flash-lite"
    ai_max_output_tokens: int = 16384

    @property
    def gemini_model(self) -> Optional[str]:
        """Backward compatibility alias for ai_model."""
        return self.ai_model


def get_settings() -> Settings:
    """Return the settings loaded from process environment variables.

    Raises:
        RuntimeError: If any required variable is missing.
    """

    discord_bot_token = os.getenv("DISCORD_BOT_TOKEN")
    google_api_key = os.getenv("GOOGLE_API_KEY")

    if not discord_bot_token:
        raise RuntimeError(
            "DISCORD_BOT_TOKEN is not set. Configure it in your environment or .env file."
        )
    if not google_api_key:
        raise RuntimeError(
            "GOOGLE_API_KEY is not set. Configure it in your environment or .env file."
        )

    guild_raw = os.getenv("GUILD_ID")
    default_guild_id = int(guild_raw) if guild_raw and guild_raw.isdigit() else None

    ai_provider_name = os.getenv("AI_PROVIDER", "gemini").lower()
    ai_model = os.getenv("AI_MODEL") or os.getenv("GEMINI_MODEL")

    system_prompt_dir = os.getenv("SYSTEM_PROMPT_DIR")
    system_prompt_filename = os.getenv("SYSTEM_PROMPT_FILENAME")
    system_prompt_path = os.path.join(system_prompt_dir, system_prompt_filename)
    
    try:
        with open(system_prompt_path, "r", encoding="utf-8") as f:
            system_prompt = f.read().strip()
    except Exception:
        system_prompt = None

    voicevox_host = os.getenv("VOICEVOX_HOST", "http://127.0.0.1:50021")
    speaker_raw = os.getenv("VOICEVOX_SPEAKER", "1")
    voicevox_config = VoiceVoxConfig.load("voicevox_config.json")


    try:
        voicevox_speaker = int(speaker_raw)
    except ValueError:
        voicevox_speaker = 1
    
    use_guild_sync = os.getenv("USE_GUILD_SYNC", "false").lower() == "true"
    latest_n_history = int(os.getenv("LATEST_N_HISTORY", "30"))
    backup_dir =  os.getenv("BACKUP_DIR", "storage/backup")
    memory_dir = os.getenv("MEMORY_DIR", "storage/memory")
    memory_update_interval = int(os.getenv("MEMORY_UPDATE_INTERVAL", "20"))
    memory_max_words = int(os.getenv("MEMORY_MAX_WORDS", "10000"))
    memory_max_chars = int(os.getenv("MEMORY_MAX_CHARS", "200000"))
    discord_safe_send_len = int(os.getenv("DISCORD_SAFE_SEND_LEN", "1800"))
    discord_preview_len = int(os.getenv("DISCORD_PREVIEW_LEN", "1500"))
    discord_max_message_len = int(os.getenv("DISCORD_MAX_MESSAGE_LEN", "1900"))
    enable_emoji_mimic = os.getenv("ENABLE_EMOJI_MIMIC", "false").lower() in ("true", "1", "yes")
    enable_reaction_triggers = os.getenv("ENABLE_REACTION_TRIGGERS", "false").lower() in ("true", "1", "yes")

    try:
        temp_raw = os.getenv("AI_TEMPERATURE", os.getenv("GEMINI_TEMPERATURE", "0.0"))
        ai_temperature = float(temp_raw)
    except (ValueError, TypeError):
        ai_temperature = 0.0

    midi_analyzer_api_url = os.getenv("MIDI_ANALYZER_API_URL", "http://127.0.0.1:11451")
    try:
        midi_analyzer_timeout = float(os.getenv("MIDI_ANALYZER_TIMEOUT", "300.0"))
    except (ValueError, TypeError):
        midi_analyzer_timeout = 300.0

    audiomidi_api_url = os.getenv("AUDIOMIDI_API_URL", "http://127.0.0.1:19198")
    try:
        audiomidi_timeout = float(os.getenv("AUDIOMIDI_TIMEOUT", "300.0"))
    except (ValueError, TypeError):
        audiomidi_timeout = 300.0

    try:
        max_temp_images = int(os.getenv("MAX_TEMP_IMAGES", "25"))
    except (ValueError, TypeError):
        max_temp_images = 25

    enable_memory_rag = os.getenv("ENABLE_MEMORY_RAG", "true").lower() in ("true", "1", "yes")
    embedding_model = os.getenv("EMBEDDING_MODEL", "models/gemini-embedding-2")
    data_analysis_model = os.getenv("DATA_ANALYSIS_MODEL", "gemini-3.5-flash-lite")
    video_analysis_model = os.getenv("VIDEO_ANALYSIS_MODEL", "gemini-3.5-flash-lite")
    try:
        ai_max_output_tokens = int(os.getenv("AI_MAX_OUTPUT_TOKENS", "16384"))
    except (ValueError, TypeError):
        ai_max_output_tokens = 16384

    return Settings(
        discord_bot_token=discord_bot_token,
        google_api_key=google_api_key,
        default_guild_id=default_guild_id,
        use_guild_sync=use_guild_sync,
        ai_model=ai_model,
        system_prompt=system_prompt,
        voicevox_host=voicevox_host,
        voicevox_speaker=voicevox_speaker,
        voicevox_config=voicevox_config,
        latest_n_history=latest_n_history,
        backup_dir=backup_dir,
        memory_dir=memory_dir,
        memory_update_interval=memory_update_interval,
        ai_provider_name=ai_provider_name,
        memory_max_words=memory_max_words,
        memory_max_chars=memory_max_chars,
        discord_safe_send_len=discord_safe_send_len,
        discord_preview_len=discord_preview_len,
        discord_max_message_len=discord_max_message_len,
        enable_emoji_mimic=enable_emoji_mimic,
        enable_reaction_triggers=enable_reaction_triggers,
        ai_temperature=ai_temperature,
        midi_analyzer_api_url=midi_analyzer_api_url,
        midi_analyzer_timeout=midi_analyzer_timeout,
        audiomidi_api_url=audiomidi_api_url,
        audiomidi_timeout=audiomidi_timeout,
        max_temp_images=max_temp_images,
        enable_memory_rag=enable_memory_rag,
        embedding_model=embedding_model,
        data_analysis_model=data_analysis_model,
        video_analysis_model=video_analysis_model,
        ai_max_output_tokens=ai_max_output_tokens,
    )

