from __future__ import annotations

import asyncio
import asyncio
from collections import defaultdict
from datetime import datetime
import hashlib
import json
import logging
import math
import os
import re
from typing import Any, Dict, List, Optional

try:
    import google.generativeai as genai
except ImportError:
    genai = None

logger = logging.getLogger(__name__)


def _cosine_similarity(vec1: list[float], vec2: list[float]) -> float:
    """Compute cosine similarity between two numeric vectors."""
    if not vec1 or not vec2 or len(vec1) != len(vec2):
        return 0.0
    dot = sum(x * y for x, y in zip(vec1, vec2))
    norm1 = math.sqrt(sum(x * x for x in vec1))
    norm2 = math.sqrt(sum(y * y for y in vec2))
    if norm1 == 0.0 or norm2 == 0.0:
        return 0.0
    return dot / (norm1 * norm2)


class MemoryService:
    """Manages persistent per-server markdown memory (memory.md) with optional RAG semantic retrieval."""

    def __init__(
        self,
        base_dir: str = "storage/memory",
        update_interval: int = 20,
        max_chars: int = 200000,
        max_words: int = 10000,
        enable_rag: bool = True,
        embedding_model: str = "models/gemini-embedding-2",
    ) -> None:
        self.base_dir = base_dir
        self.update_interval = update_interval
        self.max_chars = max_chars
        self.max_words = max_words
        self.enable_rag = enable_rag
        self.embedding_model = embedding_model
        self._guild_rag_toggles: Dict[int, bool] = {}
        self._message_counters: Dict[int, int] = defaultdict(int)
        self._locks: Dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        os.makedirs(self.base_dir, exist_ok=True)

    def get_memory_path(self, guild_id: int) -> str:
        """Return the absolute or relative path to the server's memory.md file."""
        folder_name = str(guild_id) if guild_id else "dm"
        dir_path = os.path.join(self.base_dir, folder_name)
        os.makedirs(dir_path, exist_ok=True)
        return os.path.join(dir_path, "memory.md")

    def get_embedding_cache_path(self, guild_id: int) -> str:
        """Return path to cached embeddings JSON for this server."""
        folder_name = str(guild_id) if guild_id else "dm"
        dir_path = os.path.join(self.base_dir, folder_name)
        os.makedirs(dir_path, exist_ok=True)
        return os.path.join(dir_path, "memory_embeddings.json")

    def is_rag_enabled(self, guild_id: int) -> bool:
        """Check if RAG semantic memory retrieval is enabled for this server."""
        if guild_id in self._guild_rag_toggles:
            return self._guild_rag_toggles[guild_id]
        return self.enable_rag

    def set_rag_enabled(self, guild_id: int, enabled: bool) -> None:
        """Toggle RAG semantic memory retrieval for this server."""
        self._guild_rag_toggles[guild_id] = enabled
        logger.info("Guild %s set Memory RAG to %s", guild_id, enabled)

    def _split_into_chunks(self, content: str) -> tuple[str, list[str]]:
        """Split memory.md into a fixed metadata header and individual section chunks."""
        if not content:
            return "", []

        # Find first markdown section level 2 (## )
        match = re.search(r"^##\s+", content, flags=re.MULTILINE)
        if not match:
            return content, []

        header = content[: match.start()].strip()
        body = content[match.start() :].strip()

        # Split body by sections (## Section)
        raw_sections = re.split(r"(?=(?:^|\n)##\s+)", body)
        chunks = [s.strip() for s in raw_sections if s.strip()]
        return header, chunks

    def get_relevant_memory(self, guild_id: int, query: str = "", guild_name: str = "") -> str:
        """Retrieve relevant memory sections.

        - If RAG is disabled (False): returns the entire memory.md verbatim (original behavior).
        - If RAG is enabled (True): uses Gemini Embedding 2 to retrieve only the top relevant sections.
        """
        raw_memory = self.get_memory(guild_id, guild_name)

        # 1. If RAG is disabled or query is empty or memory is short, return full memory.md
        if not self.is_rag_enabled(guild_id) or not query.strip() or len(raw_memory) < 1200 or genai is None:
            return raw_memory

        try:
            header, chunks = self._split_into_chunks(raw_memory)
            if not chunks:
                return raw_memory

            # Load or refresh cached embeddings
            cache_file = self.get_embedding_cache_path(guild_id)
            content_hash = hashlib.md5(raw_memory.encode("utf-8")).hexdigest()

            cached_data: dict[str, Any] = {}
            if os.path.exists(cache_file):
                try:
                    with open(cache_file, "r", encoding="utf-8") as f:
                        cached_data = json.load(f)
                except Exception:
                    cached_data = {}

            # Verify cache validity
            if cached_data.get("hash") != content_hash or len(cached_data.get("chunks", [])) != len(chunks):
                # Compute embeddings for all chunks in background/batch
                chunk_embeddings = []
                for chunk in chunks:
                    res = genai.embed_content(
                        model=self.embedding_model,
                        content=chunk,
                        task_type="retrieval_document"
                    )
                    chunk_embeddings.append(res.get("embedding", []))

                cached_data = {
                    "hash": content_hash,
                    "chunks": chunks,
                    "embeddings": chunk_embeddings,
                    "updated_at": datetime.now().isoformat()
                }
                tmp_cache = f"{cache_file}.tmp"
                with open(tmp_cache, "w", encoding="utf-8") as f:
                    json.dump(cached_data, f, ensure_ascii=False)
                os.replace(tmp_cache, cache_file)

            # Compute embedding for current query
            query_res = genai.embed_content(
                model=self.embedding_model,
                content=query.strip(),
                task_type="retrieval_query"
            )
            query_vec = query_res.get("embedding", [])
            if not query_vec:
                return raw_memory

            # Calculate cosine similarities
            scored_chunks = []
            for chunk_text, chunk_vec in zip(cached_data["chunks"], cached_data["embeddings"]):
                sim = _cosine_similarity(query_vec, chunk_vec)
                scored_chunks.append((sim, chunk_text))

            scored_chunks.sort(key=lambda x: x[0], reverse=True)

            # Select top-3 most relevant sections, or all sections with sim > 0.45
            selected = [c for sim, c in scored_chunks[:3]]

            # Combine header with selected sections
            result_md = f"{header}\n\n" + "\n\n".join(selected)
            logger.debug(
                "Memory RAG for guild %s: reduced %d chars to %d chars (Top sim: %.3f)",
                guild_id, len(raw_memory), len(result_md), scored_chunks[0][0] if scored_chunks else 0.0
            )
            return result_md.strip()

        except Exception as exc:
            logger.warning("Memory RAG failed for guild %s (%s). Falling back to full memory.", guild_id, exc)
            return raw_memory

    def get_default_template(self, guild_name: str = "", guild_id: int = 0) -> str:
        """Generate default initial template for server memory."""
        name = guild_name.strip() or (f"Guild {guild_id}" if guild_id else "Direct Message")
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return (
            f"# Server Memory: {name}\n\n"
            f"- **Guild Name**: {name}\n"
            f"- **Guild ID**: {guild_id}\n"
            f"- **Last Updated**: {now}\n\n"
            "## Known Members\n"
            "- No recorded members yet.\n\n"
            "## Server Facts & Lore\n"
            "- No custom facts recorded yet.\n\n"
            "## Recent Highlights\n"
            "- Memory initialized.\n"
        )

    def _inject_guild_name(self, content: str, guild_name: str) -> str:
        """Inject '- **Guild Name**: <name>' into memory content if missing."""
        if not guild_name or "- **Guild Name**:" in content:
            return content

        name = guild_name.strip()
        guild_id_match = re.search(r"(-\s*\*\*Guild ID\*\*:[^\n]*)", content, flags=re.IGNORECASE)
        if guild_id_match:
            return re.sub(
                r"(-\s*\*\*Guild ID\*\*:[^\n]*)",
                rf"- **Guild Name**: {name}\n\1",
                content,
                count=1,
                flags=re.IGNORECASE
            )

        header_match = re.search(r"(#\s*Server Memory[^\n]*\n+)", content, flags=re.IGNORECASE)
        if header_match:
            return re.sub(
                r"(#\s*Server Memory[^\n]*\n+)",
                rf"\1- **Guild Name**: {name}\n",
                content,
                count=1,
                flags=re.IGNORECASE
            )

        return f"- **Guild Name**: {name}\n\n" + content

    def get_memory(self, guild_id: int, guild_name: str = "") -> str:
        """Read and return memory.md for the guild, creating the default template if missing."""
        path = self.get_memory_path(guild_id)
        if not os.path.exists(path):
            template = self.get_default_template(guild_name, guild_id)
            self.save_memory(guild_id, template)
            return template

        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read().strip()
            if not content:
                content = self.get_default_template(guild_name, guild_id)
                self.save_memory(guild_id, content)
                return content

            # Ensure Guild Name is saved in metadata if missing
            if guild_name and "- **Guild Name**:" not in content:
                content = self._inject_guild_name(content, guild_name)
                self.save_memory(guild_id, content)

            return content
        except Exception as e:
            logger.error("Failed to read memory file %s: %s", path, e)
            return self.get_default_template(guild_name, guild_id)

    def save_memory(self, guild_id: int, content: str) -> None:
        """Save memory content atomically, respecting the maximum character limit."""
        path = self.get_memory_path(guild_id)
        sanitized = (content or "").strip()
        if len(sanitized) > self.max_chars:
            logger.warning("Memory content exceeds max_chars (%d > %d), truncating", len(sanitized), self.max_chars)
            sanitized = sanitized[: self.max_chars]

        tmp_path = f"{path}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write(sanitized + "\n")
            os.replace(tmp_path, path)
            logger.debug("Saved memory to %s (%d chars)", path, len(sanitized))
        except Exception as e:
            logger.error("Failed to write memory file %s: %s", path, e)
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

    def on_message_received(self, guild_id: int) -> bool:
        """Increment message counter for guild. Return True if update threshold is reached."""
        self._message_counters[guild_id] += 1
        logger.debug("Guild %s message counter: %d/%d", guild_id, self._message_counters[guild_id], self.update_interval)
        if self._message_counters[guild_id] >= self.update_interval:
            self._message_counters[guild_id] = 0
            return True
        return False

    def get_message_count(self, guild_id: int) -> int:
        """Return the current message count towards the next auto-update."""
        return self._message_counters[guild_id]

    def add_custom_memory(self, guild_id: int, note: str, guild_name: str = "") -> str:
        """Append a custom fact/note under '## Server Facts & Lore'."""
        content = self.get_memory(guild_id, guild_name)
        bullet = f"- {note.strip()}"

        lore_pattern = r"(##\s*Server Facts & Lore\s*\n)"
        if re.search(lore_pattern, content, flags=re.IGNORECASE):
            # Replace placeholder if present
            if "- No custom facts recorded yet." in content:
                content = content.replace("- No custom facts recorded yet.", bullet)
            else:
                content = re.sub(
                    lore_pattern,
                    rf"\1{bullet}\n",
                    content,
                    count=1,
                    flags=re.IGNORECASE
                )
        else:
            content += f"\n\n## Server Facts & Lore\n{bullet}\n"

        self.save_memory(guild_id, content)
        return content

    def clear_memory(self, guild_id: int, guild_name: str = "") -> str:
        """Reset memory file to the default blank template and reset counter."""
        self._message_counters[guild_id] = 0
        template = self.get_default_template(guild_name, guild_id)
        self.save_memory(guild_id, template)
        return template

    async def consolidate_memory(
        self,
        guild_id: int,
        guild_name: str,
        ai_provider: Any = None,
        recent_messages: Optional[List[dict]] = None,
        gemini_service: Any = None,
        max_words: Optional[int] = None
    ) -> str:
        """Summarize and compact current memory.md with recent chat history using the configured AI provider."""
        provider = ai_provider or gemini_service
        if provider is None:
            raise ValueError("An AI provider instance must be provided to consolidate memory.")

        recent_messages = recent_messages or []
        async with self._locks[guild_id]:
            current_memory = self.get_memory(guild_id, guild_name)
            if not recent_messages:
                return current_memory

            history_lines = []
            for msg in recent_messages:
                role = msg.get("role", "user")
                c = msg.get("content", "").strip()
                if c:
                    history_lines.append(f"[{role}]: {c}")

            recent_history_text = "\n".join(history_lines)
            logger.info("Consolidating memory for guild %s (%s) with %d recent messages", guild_id, guild_name, len(recent_messages))

            words_limit = max_words or self.max_words
            compacted = await provider.compact_memory_text(
                current_memory=current_memory,
                recent_history_text=recent_history_text,
                guild_name=guild_name,
                max_words=words_limit
            )

            if compacted and len(compacted.strip()) > 20:
                # Strip any accidental ```markdown wrapper
                cleaned = re.sub(r"^```(?:markdown|md)?\s*", "", compacted.strip(), flags=re.IGNORECASE)
                cleaned = re.sub(r"\s*```$", "", cleaned)
                if guild_name and "- **Guild Name**:" not in cleaned:
                    cleaned = self._inject_guild_name(cleaned, guild_name)
                self.save_memory(guild_id, cleaned)
                logger.info(
                    "\n==================== [MEMORY CONSOLIDATION RESULT] ====================\n"
                    "Guild: %s (ID: %s)\n"
                    "Updated Content (%d chars):\n%s\n"
                    "=======================================================================",
                    guild_name, guild_id, len(cleaned), cleaned
                )
                return cleaned

            return current_memory

