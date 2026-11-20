from __future__ import annotations

import asyncio
from datetime import datetime
import json
import logging
from pathlib import Path
import re
from typing import Any, Optional, Tuple, Union

logger = logging.getLogger(__name__)


class TempMediaService:
    """Manages temporary media (images and MIDI files) on a per-guild basis.

    - Images: Cached with a configurable rolling limit (default 10) in FIFO order.
    - MIDI: Persisted with timestamping and a pointer to latest.mid for instant re-analysis.
    """

    def __init__(self, base_dir: str = "storage/memory", max_images: int = 25) -> None:
        self.base_dir = Path(base_dir)
        self.max_images = max_images

    def _get_image_dir(self, guild_id: int) -> Path:
        d = self.base_dir / str(guild_id) / "temp_images"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _get_midi_dir(self, guild_id: int) -> Path:
        d = self.base_dir / str(guild_id) / "midi"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _get_media_dir(self, guild_id: int) -> Path:
        d = self.base_dir / str(guild_id) / "media"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _load_image_index(self, guild_id: int) -> list[dict]:
        index_file = self._get_image_dir(guild_id) / "index.json"
        if not index_file.exists():
            return []
        try:
            with open(index_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except Exception as exc:
            logger.warning("Failed to read image index for guild %s: %s", guild_id, exc)
            return []

    def _save_image_index(self, guild_id: int, entries: list[dict]) -> None:
        index_file = self._get_image_dir(guild_id) / "index.json"
        temp_file = index_file.with_suffix(".tmp")
        try:
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(entries, f, ensure_ascii=False, indent=2)
            temp_file.replace(index_file)
        except Exception as exc:
            logger.error("Failed to write image index for guild %s: %s", guild_id, exc)

    async def save_image(
        self,
        guild_id: int,
        attachment: Any,
        author: str = "",
        channel: str = "",
        message_text: str = "",
        filename: Optional[str] = None,
    ) -> Optional[dict]:
        """Save an incoming image attachment into the guild's temporary rolling cache.

        Args:
            guild_id: Discord server ID.
            attachment: discord.Attachment or object with .read() and .filename, or raw bytes.
            author: Username of the sender.
            channel: Channel name.
            message_text: Associated message content.
            filename: Optional explicit filename (overrides attachment.filename).

        Returns:
            Metadata dictionary for the saved image, or None if failed.
        """
        if not guild_id:
            return None

        try:
            if hasattr(attachment, "read") and callable(attachment.read):
                if asyncio.iscoroutinefunction(attachment.read):
                    data = await attachment.read()
                else:
                    data = attachment.read()
            elif isinstance(attachment, (bytes, bytearray)):
                data = bytes(attachment)
            else:
                return None

            if not data:
                return None

            img_dir = self._get_image_dir(guild_id)
            timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
            orig_name = filename or getattr(attachment, "filename", "image.png") or "image.png"
            clean_name = re.sub(r"[^\w\.-]", "_", orig_name)

            entries = self._load_image_index(guild_id)
            idx_num = len(entries) + 1
            img_id = f"img_{timestamp_str}_{idx_num}"
            file_name = f"{timestamp_str}_{idx_num}_{clean_name}"
            file_path = img_dir / file_name

            await asyncio.to_thread(file_path.write_bytes, data)

            entry = {
                "id": img_id,
                "filename": orig_name,
                "file": file_name,
                "author": author,
                "channel": channel,
                "timestamp": datetime.now().strftime("%Y/%m/%d %H:%M:%S"),
                "message_text": message_text,
                "content_type": getattr(attachment, "content_type", "image/png"),
                "size_bytes": len(data),
            }

            entries.append(entry)

            # Rolling FIFO Pruning: keep at most self.max_images
            while len(entries) > self.max_images:
                oldest = entries.pop(0)
                oldest_file = img_dir / oldest.get("file", "")
                try:
                    if oldest_file.exists():
                        oldest_file.unlink()
                except Exception as exc:
                    logger.warning("Failed to delete pruned temp image %s: %s", oldest_file, exc)

            self._save_image_index(guild_id, entries)
            logger.info("Saved temp image %s for guild %s (cached: %d/%d)", img_id, guild_id, len(entries), self.max_images)
            return entry

        except Exception as exc:
            logger.exception("Failed to save temp image in guild %s: %s", guild_id, exc)
            return None

    def get_image(self, guild_id: int, image_id: Optional[str] = "latest") -> Optional[Tuple[Path, dict]]:
        """Retrieve a cached image path and metadata by ID, filename, or 'latest'."""
        if not guild_id:
            return None

        entries = self._load_image_index(guild_id)
        if not entries:
            return None

        img_dir = self._get_image_dir(guild_id)
        target_entry = None

        if not image_id or image_id.strip().lower() in ("latest", "recent", "newest", "last"):
            target_entry = entries[-1]
        else:
            norm_id = image_id.strip().lower()
            for e in reversed(entries):
                if e.get("id", "").lower() == norm_id:
                    target_entry = e
                    break
                if norm_id in e.get("filename", "").lower() or norm_id in e.get("file", "").lower():
                    target_entry = e
                    break

        if not target_entry:
            return None

        file_path = img_dir / target_entry.get("file", "")
        if not file_path.exists():
            return None

        return file_path, target_entry

    def list_images(self, guild_id: int, limit: int = 10) -> list[dict]:
        """Return list of recent cached images for the guild."""
        entries = self._load_image_index(guild_id)
        return entries[-limit:]

    # --- MIDI Persistence ---

    def save_midi(
        self,
        guild_id: int,
        filename: str,
        midi_bytes: bytes,
        source: str = "",
        metadata: Optional[dict] = None
    ) -> Path:
        """Persist a generated or uploaded MIDI file and update latest.mid."""
        midi_dir = self._get_midi_dir(guild_id)
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        clean_name = re.sub(r"[^\w\.-]", "_", filename or "track.mid")
        if not clean_name.endswith(".mid"):
            clean_name = f"{clean_name}.mid"

        stamped_name = f"{timestamp_str}_{clean_name}"
        stamped_path = midi_dir / stamped_name
        stamped_path.write_bytes(midi_bytes)

        # Mirror to latest.mid
        latest_path = midi_dir / "latest.mid"
        latest_path.write_bytes(midi_bytes)

        meta_info = {
            "filename": filename,
            "stamped_file": stamped_name,
            "path": str(stamped_path),
            "source": source,
            "timestamp": datetime.now().strftime("%Y/%m/%d %H:%M:%S"),
            "size_bytes": len(midi_bytes),
            "metadata": metadata or {},
        }
        meta_file = midi_dir / "latest_midi.json"
        try:
            with open(meta_file, "w", encoding="utf-8") as f:
                json.dump(meta_info, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.warning("Failed to save latest_midi.json for guild %s: %s", guild_id, exc)

        logger.info("Saved MIDI %s (%d bytes) for guild %s", stamped_name, len(midi_bytes), guild_id)
        return stamped_path

    def find_midi(self, guild_id: int, query: Optional[str] = None) -> Optional[Tuple[str, bytes, dict]]:
        """Find a MIDI file by filename or query substring, or fallback to latest.mid."""
        if not guild_id:
            return None

        midi_dir = self._get_midi_dir(guild_id)
        if query and query.strip():
            clean_query = query.strip().lower()
            # Clean common extension or path parts
            clean_query = re.sub(r"^(?:sandbox:)?(?:/mnt/data/)?", "", clean_query)
            clean_query = clean_query.removesuffix(".mid").removesuffix(".midi").strip()

            if clean_query:
                candidates = sorted(
                    [f for f in midi_dir.glob("*.mid") if f.name != "latest.mid"],
                    key=lambda p: p.stat().st_mtime,
                    reverse=True
                )
                for c in candidates:
                    if clean_query in c.name.lower():
                        try:
                            meta = {"path": str(c), "filename": c.name}
                            return c.name, c.read_bytes(), meta
                        except Exception as exc:
                            logger.warning("Failed to read matched MIDI %s: %s", c, exc)
                            break

        # Fallback to latest.mid
        return self.get_latest_midi(guild_id)

    def get_latest_midi(self, guild_id: int) -> Optional[Tuple[str, bytes, dict]]:
        """Retrieve the latest cached MIDI file name, binary bytes, and metadata."""
        if not guild_id:
            return None

        midi_dir = self._get_midi_dir(guild_id)
        latest_path = midi_dir / "latest.mid"
        if not latest_path.exists():
            return None

        try:
            midi_bytes = latest_path.read_bytes()
            meta_file = midi_dir / "latest_midi.json"
            meta_info: dict[str, Any] = {}
            if meta_file.exists():
                with open(meta_file, "r", encoding="utf-8") as f:
                    meta_info = json.load(f)
            filename = meta_info.get("filename") or "latest.mid"
            return filename, midi_bytes, meta_info
        except Exception as exc:
            logger.warning("Failed to read latest MIDI for guild %s: %s", guild_id, exc)
            return None

    # --- Generic Media (Audio / Video / Images) Persistence ---

    def save_media(
        self,
        guild_id: int,
        filename: str,
        media_bytes: bytes,
        media_type: str = "audio",
        metadata: Optional[dict] = None
    ) -> Path:
        """Persist downloaded/processed audio or video media and update latest pointer."""
        media_dir = self._get_media_dir(guild_id)
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        clean_name = re.sub(r"[^\w\.-]", "_", filename or "media_file")

        stamped_name = f"{timestamp_str}_{clean_name}"
        stamped_path = media_dir / stamped_name
        stamped_path.write_bytes(media_bytes)

        # Mirror pointer
        ext = Path(clean_name).suffix or ".bin"
        latest_path = media_dir / f"latest{ext}"
        latest_path.write_bytes(media_bytes)

        meta_info = {
            "filename": filename,
            "stamped_file": stamped_name,
            "path": str(stamped_path),
            "media_type": media_type,
            "timestamp": datetime.now().strftime("%Y/%m/%d %H:%M:%S"),
            "size_bytes": len(media_bytes),
            "metadata": metadata or {},
        }
        meta_file = media_dir / "latest_media.json"
        try:
            with open(meta_file, "w", encoding="utf-8") as f:
                json.dump(meta_info, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.warning("Failed to save latest_media.json for guild %s: %s", guild_id, exc)

        logger.info("Saved media %s (%d bytes) for guild %s", stamped_name, len(media_bytes), guild_id)
        return stamped_path

    def get_latest_media(
        self,
        guild_id: int,
        media_type: str = "any",
        filename: Optional[str] = None
    ) -> Optional[Tuple[str, bytes, dict]]:
        """Retrieve cached media file (MIDI, audio, video, or image) by type or specific filename."""
        if not guild_id:
            return None

        norm_type = (media_type or "any").strip().lower()

        # 1. MIDI requests
        if norm_type in ("midi", "mid"):
            return self.find_midi(guild_id, query=filename)

        # 2. Image requests
        if norm_type in ("image", "img", "png", "jpg", "jpeg", "webp"):
            img_res = self.get_image(guild_id, filename or "latest")
            if img_res:
                path, meta = img_res
                try:
                    return meta.get("filename") or path.name, path.read_bytes(), meta
                except Exception as exc:
                    logger.warning("Failed to read cached image %s: %s", path, exc)
            return None

        # 3. Audio / Video / Generic media
        media_dir = self._get_media_dir(guild_id)
        if filename and filename.strip():
            clean_fn = filename.strip().lower()
            clean_fn = re.sub(r"^(?:sandbox:)?(?:/mnt/data/)?", "", clean_fn)
            candidates = sorted(
                [f for f in media_dir.glob("*") if f.is_file() and not f.name.startswith("latest")],
                key=lambda p: p.stat().st_mtime,
                reverse=True
            )
            for c in candidates:
                if clean_fn in c.name.lower():
                    try:
                        return c.name, c.read_bytes(), {"path": str(c), "filename": c.name}
                    except Exception as exc:
                        logger.warning("Failed to read matched media %s: %s", c, exc)
                        break

        meta_file = media_dir / "latest_media.json"
        if meta_file.exists():
            try:
                with open(meta_file, "r", encoding="utf-8") as f:
                    meta_info = json.load(f)
                target_path = Path(meta_info.get("path", ""))
                if target_path.exists():
                    return meta_info.get("filename") or target_path.name, target_path.read_bytes(), meta_info
            except Exception as exc:
                logger.warning("Failed to read latest_media for guild %s: %s", guild_id, exc)

        # Fallback to MIDI if any or latest
        if norm_type in ("any", "latest", "file", "all"):
            midi_res = self.find_midi(guild_id, query=filename)
            if midi_res:
                return midi_res
            img_res = self.get_image(guild_id, filename or "latest")
            if img_res:
                path, meta = img_res
                try:
                    return meta.get("filename") or path.name, path.read_bytes(), meta
                except Exception:
                    pass

        return None


