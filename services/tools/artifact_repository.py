from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class ToolArtifact:
    """Represents a persisted execution record of a tool."""
    key: str
    guild_id: int
    tool_name: str
    timestamp: str
    args: Dict[str, Any]
    summary: str
    full_output: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> ToolArtifact:
        return cls(
            key=data.get("key", ""),
            guild_id=int(data.get("guild_id", 0)),
            tool_name=data.get("tool_name", ""),
            timestamp=data.get("timestamp", ""),
            args=data.get("args", {}),
            summary=data.get("summary", ""),
            full_output=data.get("full_output", ""),
        )


class ToolArtifactRepository:
    """Repository Pattern for persisting and querying tool execution artifacts under storage/memory/{guild_id}/tools/."""

    def __init__(self, base_dir: str = "storage/memory", max_artifacts: int = 50) -> None:
        self.base_dir = base_dir
        self.max_artifacts = max_artifacts
        os.makedirs(self.base_dir, exist_ok=True)

    def _get_tools_dir(self, guild_id: int) -> str:
        folder_name = str(guild_id) if guild_id else "dm"
        tools_dir = os.path.join(self.base_dir, folder_name, "tools")
        os.makedirs(tools_dir, exist_ok=True)
        return tools_dir

    def _get_index_path(self, guild_id: int) -> str:
        return os.path.join(self._get_tools_dir(guild_id), "index.json")

    def _load_index(self, guild_id: int) -> List[Dict[str, Any]]:
        index_path = self._get_index_path(guild_id)
        if not os.path.exists(index_path):
            return []
        try:
            with open(index_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as exc:
            logger.warning("Failed to read tool index at %s: %s", index_path, exc)
            return []

    def _save_index(self, guild_id: int, index: List[Dict[str, Any]]) -> None:
        index_path = self._get_index_path(guild_id)
        try:
            with open(index_path, "w", encoding="utf-8") as f:
                json.dump(index, f, ensure_ascii=False, indent=2, default=str)
        except Exception as exc:
            logger.error("Failed to write tool index at %s: %s", index_path, exc)

    @staticmethod
    def _slugify(text: str) -> str:
        """Create a clean ASCII-friendly slug from text/URL for file naming."""
        text = re.sub(r"https?://(?:www\.)?", "", text)
        text = re.sub(r"[^\w\s-]", "", text).strip().lower()
        slug = re.sub(r"[-\s]+", "_", text)
        return slug[:30] if slug else "result"

    @staticmethod
    def _extract_target(args: Dict[str, Any]) -> str:
        """Extract primary target identifier (query, URL, filename, or action) from arguments."""
        if args.get("query"):
            return str(args["query"]).strip()
        if args.get("url"):
            return str(args["url"]).strip()
        if args.get("filename"):
            return str(args["filename"]).strip()
        if args.get("midi_path"):
            return Path(str(args["midi_path"])).name
        if "files" in args and isinstance(args["files"], (list, tuple)) and args["files"]:
            first_f = args["files"][0]
            if isinstance(first_f, (list, tuple)) and len(first_f) > 0:
                return str(first_f[0])
            if isinstance(first_f, str):
                return str(first_f)
        if args.get("action"):
            return str(args["action"]).strip()
        if args.get("user_prompt"):
            return str(args["user_prompt"]).strip()
        return ""

    def _generate_key(self, tool_name: str, args: Dict[str, Any]) -> str:
        now_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        raw_target = self._extract_target(args)
        slug = self._slugify(str(raw_target))
        return f"{now_str}_{tool_name}_{slug}"

    @classmethod
    def _extract_summary(cls, tool_name: str, args: Dict[str, Any], output: str, max_chars: int = 300) -> str:
        """Derive a direct summary by taking the first ~300 characters of the markdown output."""
        target = cls._extract_target(args)
        target_str = f" for '{target}'" if target else ""

        # Unmask markdown links [text](url) -> text
        clean = re.sub(r"\[(.*?)\]\(.*?\)", r"\1", output or "").strip()
        # Collapse multiple whitespace/newlines into clean readable prose
        clean_text = " ".join(clean.split())
        if len(clean_text) > max_chars:
            clean_text = clean_text[: max_chars - 3].rstrip() + "..."

        return f"{tool_name}{target_str}: {clean_text}" if clean_text else f"{tool_name}{target_str}"

    def save(
        self,
        guild_id: int,
        tool_name: str,
        args: Dict[str, Any],
        output: str,
        summary: Optional[str] = None
    ) -> ToolArtifact:
        """Save a new tool execution artifact and update the index."""
        tools_dir = self._get_tools_dir(guild_id)
        key = self._generate_key(tool_name, args)
        timestamp = datetime.now().strftime("%Y/%m/%d %H:%M:%S")
        final_summary = summary or self._extract_summary(tool_name, args, output)

        artifact = ToolArtifact(
            key=key,
            guild_id=guild_id,
            tool_name=tool_name,
            timestamp=timestamp,
            args=args,
            summary=final_summary,
            full_output=output
        )

        # 1. Save artifact JSON file
        file_path = os.path.join(tools_dir, f"{key}.json")
        try:
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(artifact.to_dict(), f, ensure_ascii=False, indent=2, default=str)
        except Exception as exc:
            logger.error("Failed to write tool artifact %s: %s", file_path, exc)

        # 2. Update index
        index = self._load_index(guild_id)
        index_entry = {
            "key": key,
            "tool": tool_name,
            "query": self._extract_target(args),
            "timestamp": timestamp,
            "summary": final_summary,
            "file": f"{key}.json"
        }
        index.insert(0, index_entry)

        # 3. Prune old artifacts if exceeding max_artifacts
        if len(index) > self.max_artifacts:
            to_remove = index[self.max_artifacts:]
            index = index[:self.max_artifacts]
            for item in to_remove:
                old_file = os.path.join(tools_dir, item.get("file", ""))
                if os.path.exists(old_file):
                    try:
                        os.unlink(old_file)
                    except Exception:
                        pass

        self._save_index(guild_id, index)
        logger.info("Saved tool artifact '%s' for guild %s", key, guild_id)
        return artifact

    def get(self, guild_id: int, key: str) -> Optional[ToolArtifact]:
        """Retrieve full ToolArtifact by key."""
        if not key:
            return None
        tools_dir = self._get_tools_dir(guild_id)
        file_path = os.path.join(tools_dir, f"{key}.json")
        if not os.path.exists(file_path):
            return None

        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return ToolArtifact.from_dict(data)
        except Exception as exc:
            logger.error("Failed to read tool artifact %s: %s", file_path, exc)
            return None

    def search(self, guild_id: int, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        """Search past tool records across index metadata by query keywords."""
        index = self._load_index(guild_id)
        if not query or not query.strip():
            return index[:limit]

        q = query.strip().lower()
        results = []
        for item in index:
            searchable_fields = [
                item.get("key", ""),
                item.get("tool", ""),
                item.get("query", ""),
                item.get("summary", ""),
            ]
            if any(q in f.lower() for f in searchable_fields):
                results.append(item)
                if len(results) >= limit:
                    break
        return results

    def list_recent(self, guild_id: int, limit: int = 5) -> List[Dict[str, Any]]:
        """Return the most recent tool execution entries from the index."""
        index = self._load_index(guild_id)
        return index[:limit]

