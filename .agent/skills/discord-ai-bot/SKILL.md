---
name: discord-ai-bot
description: >-
  Comprehensive architectural guidelines, design patterns, SOLID principles, and development runbook for the Discord AI Assistant Bot.
---

# Discord AI Assistant Bot - Developer & Architecture Skill

This document defines the architectural standards, design patterns, SOLID principles, and operational runbooks for maintaining and extending the Discord AI Assistant Bot.

---

## 1. Architectural Overview & Design Patterns

The codebase follows a modular, decoupled architecture adhering to the **SOLID principles**:

```mermaid
flowchart TD
    subgraph Core["Bot Core (DIP)"]
        Bot["AIBot (commands.Bot subclass)"]
        Settings["Settings (utils/config.py)"]
    end

    subgraph Providers["LLM Provider Strategy & Factory"]
        Base["BaseAIProvider (Interface)"]
        Gemini["GeminiProvider (Default)"]
        Factory["AIProviderFactory"]
        Factory --> Base
        Base <|-- Gemini
    end

    subgraph Helpers["Context & Adapters (Facade / Adapter)"]
        GC["GuildContext(id, name)"]
        Req["require_service()"]
        Adapter["InteractionAdapter (Message -> Interaction)"]
    end

    subgraph Services["Domain Services (SRP)"]
        Playback["VoicePlaybackService"]
        Memory["MemoryService"]
        History["ChatHistoryManager"]
        Backup["BackupService"]
        VoiceVox["VoiceVoxService"]
        Responder["AIResponder"]
    end

    subgraph Cogs["Modular Cogs (SRP)"]
        ChatCog["cogs/chat_cog.py"]
        VoiceCog["cogs/voice_cog.py"]
        VoiceVoxCog["cogs/voicevox_cog.py"]
        MemoryCog["cogs/memory_cog.py"]
        SettingsCog["cogs/settings_cog.py"]
        ToolsCog["cogs/tools_cog.py (/search, /browse, /youtube)"]
    end

    subgraph ToolSystem["Tool Subsystem (Command & Registry)"]
        BaseTool["BaseTool (services/tools/base.py)"]
        ToolReg["ToolRegistry (services/tools/registry.py)"]
        SearchTool["WebSearchTool (DuckDuckGo)"]
        FetchTool["FetchUrlTool (aiohttp + bs4)"]
        YouTubeTool["YouTubeTool (youtube-transcript-api)"]
        MemTool["MemoryTool (MemoryService)"]
        ToolReg --> BaseTool
        BaseTool <|-- SearchTool
        BaseTool <|-- FetchTool
        BaseTool <|-- YouTubeTool
        BaseTool <|-- MemTool
    end

    Bot --> Providers
    Bot --> Services
    Bot --> ToolSystem
    Cogs --> Helpers
    Cogs --> Services
    ToolsCog --> ToolReg
    Responder --> ToolReg
    Gemini --> ToolReg
```

### Applied Design Patterns

| Pattern | Implementation | Purpose |
| :--- | :--- | :--- |
| **Command & Registry** | [`services/tools/`](file:///data/Programming/discord-ai-assistant-bot/services/tools/) | Encapsulates tools (`WebSearchTool`, `FetchUrlTool`, `YouTubeTool`, `MemoryTool`) under `BaseTool` and dispatches via `ToolRegistry` for both autonomous AI tool execution and explicit slash commands. |
| **Strategy & Factory** | [`services/providers/`](file:///data/Programming/discord-ai-assistant-bot/services/providers/) | Abstracts LLMs (`BaseAIProvider`). `AIProviderFactory` dynamically registers and instantiates providers (`gemini`, and future `openai`, `anthropic`, `ollama`). |
| **Facade** | [`utils/discord_context.py`](file:///data/Programming/discord-ai-assistant-bot/utils/discord_context.py) | `GuildContext` consolidates guild ID and name extraction. `require_service` provides a single guard function for service availability. |
| **Adapter** | [`utils/interaction_adapter.py`](file:///data/Programming/discord-ai-assistant-bot/utils/interaction_adapter.py) | `InteractionAdapter` wraps `discord.Message` into the `discord.Interaction` interface so `VoicePlaybackService` can process both uniformly. |
| **Service / Facade** | [`services/voice_playback.py`](file:///data/Programming/discord-ai-assistant-bot/services/voice_playback.py) | Encapsulates VoiceVox synthesis, WAV-to-MP3 compression, Discord voice streaming, cleanup callbacks, and followup responses. |
| **Dependency Inversion** | [`bot.py`](file:///data/Programming/discord-ai-assistant-bot/bot.py) | `AIBot(commands.Bot)` explicitly types all service dependencies instead of monkey-patching `bot` with `setattr`. |

---

## 2. Directory Structure

```text
├── bot.py                        # AIBot entrypoint, lifecycle, and cog loader
├── cogs/                         # Modular Discord Cogs (Single Responsibility)
│   ├── chat_cog.py               # /q, /ask, /imginfo, /fix_grammar, on_message
│   ├── voice_cog.py              # /voice_channel_join, /voice_channel_exit, /voice
│   ├── voicevox_cog.py           # VoiceVox parameters & configs
│   ├── memory_cog.py             # /memory group, /toggle_memory
│   ├── settings_cog.py           # Model switching, system prompt, toggles, /help
│   ├── tools_cog.py              # /search, /browse, /youtube slash commands
│   └── ai_cog.py                 # Backward-compatibility facade
├── services/                     # Domain business logic
│   ├── tools/                    # Pluggable Tool Command Subsystem
│   │   ├── base.py               # BaseTool abstract Command interface
│   │   ├── registry.py           # ToolRegistry dispatcher
│   │   ├── web_search_tool.py    # DuckDuckGo live search
│   │   ├── image_search_tool.py  # DuckDuckGo image search (pose refs, artwork, photos)
│   │   ├── image_crawl_tool.py   # HTML image crawler (extracts <img> & og:image from URLs)
│   │   ├── fetch_url_tool.py     # HTML scraping & readability
│   │   ├── youtube_tool.py       # YouTube transcript & metadata
│   │   ├── recall_tool.py        # Historical tool artifact keyword recall
│   │   ├── artifact_repository.py# Disk artifact persistence repository
│   │   └── memory_tool.py        # Autonomous memory operations
│   ├── providers/                # Pluggable AI LLM Providers
│   │   ├── base.py               # BaseAIProvider abstract interface
│   │   ├── gemini_provider.py    # Google Gemini implementation
│   │   └── factory.py            # AIProviderFactory registry
│   ├── gemini.py                 # Re-exports GeminiProvider as GeminiService
│   ├── voice_playback.py         # TTS synthesis & voice channel streaming
│   ├── memory_service.py         # Server memory.md management & compaction
│   ├── chat_history.py           # Rolling in-memory chat history
│   ├── backup_service.py         # Audio (MP3) & Text backup service
│   ├── voicevox.py               # VoiceVox HTTP API client
│   └── voice_config.py           # VoiceVox configuration schemas
├── utils/                        # Utilities & Cross-cutting helpers
│   ├── discord_context.py        # GuildContext & require_service guard
│   ├── interaction_adapter.py    # Message -> Interaction adapter
│   ├── config.py                 # Settings dataclass & env loader
│   └── text.py                   # Regex text sanitizers
└── storage/                      # File persistence
    ├── memory/<guild_id>/        # Persistent per-server memory.md files
    └── backup/                   # Audio (MP3) & Text conversation archives
```

---

## 3. How to Extend: Adding a New AI Provider

To add another LLM provider (e.g. OpenAI, Anthropic, Ollama, Groq):

1. **Create `services/providers/openai_provider.py`**:
   ```python
   from services.providers.base import BaseAIProvider

   class OpenAIProvider(BaseAIProvider):
       def __init__(self, api_key: str, model_name: str = "gpt-4o", system_prompt: str = ""):
           self._model_name = model_name
           self._system_prompt = system_prompt
           # Initialize client...

       @property
       def provider_name(self) -> str:
           return "openai"

       # Implement all abstract methods from BaseAIProvider...
   ```

2. **Register in `AIProviderFactory`**:
   ```python
   from services.providers.factory import AIProviderFactory
   from services.providers.openai_provider import OpenAIProvider

   AIProviderFactory.register("openai", OpenAIProvider)
   ```

3. **Configure in `.env`**:
   ```bash
   AI_PROVIDER=openai
   OPENAI_API_KEY=sk-...
   AI_MODEL=gpt-4o
   ```
   No changes to Cogs, Responders, or Playback services are required (Open/Closed Principle).

---

## 4. Coding Conventions & Best Practices

### A. Provider-Agnostic Naming Standard
Generic domain services (`AIResponder`, `MemoryService`), cogs (`ChatCog`, `SettingsCog`), and utilities must **never** hardcode provider-specific identifiers (e.g. `gemini_service`, `self.gemini`, `gemini_model`).
- Use `ai_provider: BaseAIProvider` instead of `gemini_service`.
- Use `ai_model` instead of `gemini_model`.
- Slash command is `/change_model` (with `/change_gemini_model` kept as a backward-compatible alias).
- Provider-specific names (e.g. `gemini_history`, Google SDK calls) are strictly confined within their respective provider implementations (e.g. `GeminiProvider`).

### B. No Hardcoded Numbers - Everything Configurable
Never hardcode magic numbers (e.g. `[:1500]`, `<= 1800`, `1900`, `3000 words`) in business logic or cogs. All limits must be exposed via `Settings` and loaded from `.env`:

| Setting / Env Var | Default | Purpose |
| :--- | :--- | :--- |
| `MEMORY_MAX_WORDS` | `10000` | Word budget for LLM compaction of `memory.md` (allows large server context) |
| `MEMORY_MAX_CHARS` | `200000` | Hard character clamp for `memory.md` on disk |
| `DISCORD_SAFE_SEND_LEN` | `1800` | Threshold length before attaching text as a `.txt` file (Discord 2000-char limit safety) |
| `DISCORD_PREVIEW_LEN` | `1500` | Truncation length for in-message preview text when file attachment is used |
| `DISCORD_MAX_MESSAGE_LEN` | `1900` | Truncation length for TTS and direct chat responses |

### C. Slash Command Context & Service Guards
When creating or editing Discord slash commands, **never repeat manual guild extraction or service checks**:

#### Bad Practice (Anti-pattern):
```python
# AVOID THIS:
guild_id = interaction.guild_id or 0
guild_name = interaction.guild.name if interaction.guild else "Direct Message"
if not self.memory_service:
    await interaction.response.send_message("Memory service is not available.", ephemeral=True)
    return
```

#### Good Practice (SOLID / Facade):
```python
# DO THIS:
from utils.discord_context import GuildContext, require_service

ctx = GuildContext.from_interaction(interaction)
if not await require_service(interaction, self.memory_service, "Memory service"):
    return

content = self.memory_service.get_memory(ctx.id, ctx.name)
```

---

## 5. Persistent Server Memory (`memory.md`) Rules

- **Storage**: `storage/memory/{guild_id}/memory.md` (or `storage/memory/dm/memory.md` for DMs).
- **Auto-Update**: Triggered every 10 messages in `cogs/chat_cog.py` via `asyncio.create_task` so chat replies are never blocked.
- **Compaction**: Uses LLM summarization to synthesize existing `memory.md` + recent 10 messages into structured sections:
  - `# Server Memory: <Guild Name>`
  - `## Known Members` (user roles, topics, interests)
  - `## Server Facts & Lore` (server rules, inside jokes)
  - `## Recent Highlights` (key events summary)
- **Memory Capacity**:
  - LLM compaction target: default **10,000 words** (`MEMORY_MAX_WORDS`), allowing rich long-term knowledge retention.
  - Disk safety clamp: default **200,000 characters** (`MEMORY_MAX_CHARS`).
- **Discord Message Limit Separation**:
  - Discord enforces a 2,000-character limit per message.
  - Server memory is internal to the LLM context and disk storage, **not** constrained by Discord's 2,000-char message limit.
  - Displaying memory via `/memory show` automatically attaches a `.txt` file with a 1,500-char preview if content exceeds `DISCORD_SAFE_SEND_LEN` (1,800 chars).

---

## 6. Testing & Development Runbook

### Run Unit Tests
```bash
poetry run pytest -v
```

### Start Bot in Development
```bash
# Takopi Persona
ENV_FILE=.env.takopi USE_GUILD_SYNC=False poetry run python bot.py

# Shizuka Persona
ENV_FILE=.env.shizuka USE_GUILD_SYNC=False poetry run python bot.py
```

### Voice Channel DAVE Requirements
- Modern Discord voice channels enforce the DAVE end-to-end encryption protocol.
- Handled by `discord.py >= 2.7.1` + `davey >= 0.2.0`.
- All TTS backups are converted on-the-fly to MP3 via FFmpeg pipes to prevent disk exhaustion.

---

## 7. Natural Language & Tool Usage Rules: Strict Ban on Regex Pattern Matching

### ❌ Anti-Pattern: Never Use Regex / Pattern Matching for Natural Language Intents
- **Strictly Prohibited**: Never write hardcoded regular expressions or keyword lists (e.g. `r"(?:調べてくる|去查|馬上查)"`) to detect user intentions, trigger tools, or police model text responses.
- **Why**: Hardcoded pattern matching fails in multilingual contexts (Japanese, Traditional Chinese, English, slang, typos, novel phrasings) and creates fragile, unmaintainable code.
- **Correct Solution**:
  1. Rely on clear, language-agnostic **Autonomous Tool Calling Protocols** in the model's System Instructions.
  2. Use native model Function Calling / Tool Calling schemas.
  3. Store and index tool execution records in `ToolArtifactRepository` so the LLM can query its own history autonomously via `recall_tool_result(query="...")`.

### 📂 Tool Artifact Repository Pattern
- **Storage**: `storage/memory/{guild_id}/tools/{key}.json` + `index.json`.
- **Purpose**: Persist every web search, scraped URL, and YouTube transcript with timestamp, query args, and summaries.
- **Autonomous AI Recall**: AI uses `recall_tool_result(query="<keyword>")` to retrieve any past search (even 10+ records ago) without forcing the user to use slash commands or remember keys.
- **VoiceVox Optimization**: VoiceVox TTS synthesis is strictly triggered only when the bot is connected to a voice channel or `attach_audio_file=True`. Pure text chats outside voice channels skip audio synthesis entirely.


