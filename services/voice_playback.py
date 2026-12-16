from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import tempfile
from typing import Optional, Union

import aiohttp
import discord
from PIL import Image, ImageDraw, ImageFont

from services.backup_service import BackupService
from services.voicevox import VoiceVoxService

logger = logging.getLogger(__name__)


class VoicePlaybackService:
    """Service / Facade Pattern for VoiceVox TTS synthesis, audio backup, and voice channel playback."""

    def __init__(
        self,
        bot: discord.Client,
        voicevox_service: Optional[VoiceVoxService] = None,
        backup_service: Optional[BackupService] = None,
        backup_audio: bool = True,
        backup_text: bool = True,
        max_len: int = 1900,
        guild_settings: Optional[Any] = None,
    ) -> None:
        self.bot = bot
        self.voicevox_service = voicevox_service
        self.backup_service = backup_service
        self.backup_audio = backup_audio
        self.backup_text = backup_text
        self.max_len = max_len
        self.guild_settings = guild_settings

    @staticmethod
    def strip_internal_directives(text: str) -> str:
        """Strip internal AI-only HTML directive comments before displaying to Discord users."""
        if not text:
            return ""
        text = re.sub(
            r"<!--\s*\[CRITICAL[^\]]*INSTRUCTION FOR AI\][\s\S]*?-->\s*",
            "",
            text,
            flags=re.IGNORECASE,
        )
        text = re.sub(r"(?m)^<!–\s*\[CRITICAL[^\n]*\n*", "", text, flags=re.IGNORECASE)
        return text.strip()

    @staticmethod
    def split_content(content: str, max_chunk_len: int = 1850) -> list[str]:
        """Split content intelligently along newlines without exceeding max_chunk_len."""
        if not content:
            return [""]
        if len(content) <= max_chunk_len:
            return [content]

        chunks: list[str] = []
        current_chunk: list[str] = []
        current_len = 0

        paragraphs = content.split("\n")
        for p in paragraphs:
            p_len = len(p) + 1  # Account for newline
            if len(p) > max_chunk_len:
                if current_chunk:
                    chunks.append("\n".join(current_chunk))
                    current_chunk = []
                    current_len = 0
                for i in range(0, len(p), max_chunk_len):
                    chunks.append(p[i:i + max_chunk_len])
                continue

            if current_len + p_len > max_chunk_len and current_chunk:
                chunks.append("\n".join(current_chunk))
                current_chunk = [p]
                current_len = len(p)
            else:
                current_chunk.append(p)
                current_len += p_len

        if current_chunk:
            chunks.append("\n".join(current_chunk))

        return [c for c in chunks if c.strip()] or [content[:max_chunk_len]]

    @staticmethod
    def build_image_collage(images_data: list[bytes], max_cols: int = 4) -> bytes:
        """Compose multiple images into a single unified grid collage (not limited to 2x2).

        Args:
            images_data: List of raw image bytes.
            max_cols: Maximum columns for grid arrangement.

        Returns:
            JPEG encoded bytes of the final composite collage, or b"" if failed.
        """
        if not images_data:
            return b""

        pil_images: list[Image.Image] = []
        for data in images_data:
            try:
                im = Image.open(io.BytesIO(data))
                im.load()
                pil_images.append(im.convert("RGB"))
            except Exception as exc:
                logger.debug("Failed to decode image for collage: %s", exc)

        if not pil_images:
            return b""

        n = len(pil_images)
        if n == 1:
            out = io.BytesIO()
            pil_images[0].save(out, format="JPEG", quality=90)
            return out.getvalue()

        # Dynamic grid layout calculation
        if n <= 3:
            cols = n
        elif n == 4:
            cols = 2
        elif n <= 6:
            cols = 3
        elif n <= 8:
            cols = 4
        elif n == 9:
            cols = 3
        else:
            cols = min(max_cols, 4)

        rows = (n + cols - 1) // cols

        cell_w, cell_h = 480, 480
        gap = 8
        total_w = cols * cell_w + (cols - 1) * gap
        total_h = rows * cell_h + (rows - 1) * gap

        canvas = Image.new("RGB", (total_w, total_h), color=(43, 45, 49))  # Discord #2B2D31
        draw = ImageDraw.Draw(canvas)

        try:
            font = ImageFont.load_default(size=18)
        except TypeError:
            font = ImageFont.load_default()

        for idx, img in enumerate(pil_images):
            col = idx % cols
            row = idx // cols
            x_offset = col * (cell_w + gap)
            y_offset = row * (cell_h + gap)

            img_ratio = img.width / img.height
            cell_ratio = cell_w / cell_h
            if img_ratio > cell_ratio:
                new_w = cell_w
                new_h = max(1, int(cell_w / img_ratio))
            else:
                new_h = cell_h
                new_w = max(1, int(cell_h * img_ratio))

            resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
            pos_x = x_offset + (cell_w - new_w) // 2
            pos_y = y_offset + (cell_h - new_h) // 2
            canvas.paste(resized, (pos_x, pos_y))

            # Draw numbered badge [idx + 1] matching numbered list in text
            badge_text = str(idx + 1)
            bx, by = x_offset + 10, y_offset + 10
            bw, bh = 28, 28
            draw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=6, fill=(24, 25, 28), outline=(255, 255, 255))
            draw.text((bx + 9, by + 5), badge_text, fill=(255, 255, 255), font=font)

        out = io.BytesIO()
        canvas.save(out, format="JPEG", quality=88, optimize=True)
        return out.getvalue()

    @classmethod
    async def fetch_image_attachments(
        cls, text: str, max_images: int = 10
    ) -> tuple[list[discord.File], list[str]]:
        """Scan text for direct image URLs, download them concurrently, and assemble into a unified collage.

        If only 1 image is found, returns that single image file.
        If 2 or more images are found, generates a single composite grid collage (images_collage.jpg)
        so Discord never limits to 2x2 or renders images individually one by one.

        Returns:
            A tuple of (downloaded_files, successfully_downloaded_urls).
        """
        pattern = r"https?://[^\s<>\"'\)]+?\.(?:jpg|jpeg|png|webp|gif)(?:\?[^\s<>\"'\)]+)?"
        raw_matches = re.findall(pattern, text, re.IGNORECASE)
        if not raw_matches:
            return [], []

        seen: set[str] = set()
        unique_urls: list[str] = []
        for raw in raw_matches:
            u = raw.rstrip(").,;:!?'\"")
            if u not in seen:
                seen.add(u)
                unique_urls.append(u)

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
        }
        timeout = aiohttp.ClientTimeout(total=8, sock_connect=4)

        async def _download(session: aiohttp.ClientSession, url: str) -> tuple[Optional[bytes], Optional[str], str]:
            try:
                async with session.get(url) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        if 0 < len(data) <= 8 * 1024 * 1024:
                            ext = "jpg"
                            for e in ("png", "webp", "gif", "jpeg"):
                                if f".{e}" in url.lower():
                                    ext = e
                                    break
                            return data, url, ext
            except Exception as img_exc:
                logger.debug("Failed to download image %s: %s", url, img_exc)
            return None, None, "jpg"

        try:
            async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
                tasks = [
                    _download(session, url)
                    for url in unique_urls[:max_images]
                ]
                results = await asyncio.gather(*tasks)
        except Exception as sess_exc:
            logger.exception("Error in fetch_image_attachments: %s", sess_exc)
            results = []

        valid_downloads = [(data, url, ext) for data, url, ext in results if data is not None and url is not None]
        if not valid_downloads:
            return [], []

        downloaded_urls = [url for _, url, _ in valid_downloads]
        raw_bytes_list = [data for data, _, _ in valid_downloads]

        if len(valid_downloads) == 1:
            data, _, ext = valid_downloads[0]
            files = [discord.File(io.BytesIO(data), filename=f"image_1.{ext}")]
        else:
            collage_bytes = await asyncio.to_thread(cls.build_image_collage, raw_bytes_list)
            if collage_bytes:
                files = [discord.File(io.BytesIO(collage_bytes), filename="images_collage.jpg")]
            else:
                files = [
                    discord.File(io.BytesIO(data), filename=f"image_{i}.{ext}")
                    for i, (data, _, ext) in enumerate(valid_downloads, start=1)
                ]

        return files, downloaded_urls

    async def play_or_reply(
        self,
        interaction: Union[discord.Interaction, Any],
        answer: str,
        attach_audio_file: bool = True,
        mention_user: bool = True,
        extra_files: Optional[list[discord.File]] = None,
    ) -> None:
        """Synthesize VoiceVox audio, stream to connected voice channel, and send reply."""
        # Strip internal AI-only HTML directive comments (e.g. from direct slash command tool outputs)
        answer = self.strip_internal_directives(answer or "")

        # Only synthesize VoiceVox audio if bot is connected to a voice channel or audio attachment is requested
        voice_client: Optional[discord.VoiceClient] = None
        if hasattr(interaction, "guild") and interaction.guild:
            voice_client = discord.utils.get(self.bot.voice_clients, guild=interaction.guild)

        need_voice = bool(voice_client and voice_client.is_connected()) or attach_audio_file

        guild_id = interaction.guild.id if getattr(interaction, "guild", None) else 0
        from services.guild_settings_service import resolve_guild_settings
        gs = resolve_guild_settings(self.guild_settings, self.bot)
        guild_speaker = gs.get(guild_id, "voicevox_speaker", None) if (gs and guild_id) else None
        effective_backup_text = bool(gs.get(guild_id, "backup_text", self.backup_text)) if (gs and guild_id) else self.backup_text
        effective_backup_audio = bool(gs.get(guild_id, "backup_audio", self.backup_audio)) if (gs and guild_id) else self.backup_audio

        wav_bytes: Optional[bytes] = None
        if need_voice and self.voicevox_service is not None:
            try:
                if guild_speaker is not None:
                    wav_bytes = await self.voicevox_service.synthesize(answer, speaker=int(guild_speaker))
                else:
                    wav_bytes = await self.voicevox_service.synthesize(answer)
            except Exception as exc:
                logger.warning("VoiceVox synthesis error: %s. Falling back to text-only.", exc)
                wav_bytes = None

        speaker_id = int(guild_speaker) if guild_speaker is not None else (self.voicevox_service.default_speaker if self.voicevox_service else 1)

        # Optionally prepend user mention
        content = answer
        if mention_user and hasattr(interaction, "user") and interaction.user:
            content = f"<@{interaction.user.id}> {answer}"

        # Text backup
        if effective_backup_text and self.backup_service:
            self.backup_service.backup_text(content, speaker_id, guild_id)

        # Pre-fetch image attachments (up to 10 images concurrently) and assemble into a single collage
        image_files, downloaded_urls = await self.fetch_image_attachments(content, max_images=10)

        # Wrap ALL direct image URLs in <...> so Discord suppresses separate vertical embed cards,
        # ensuring only the unified composite collage (or single image) is displayed
        img_pattern = r"(?<!<)(https?://[^\s<>\"'\)]+?\.(?:jpg|jpeg|png|webp|gif)(?:\?[^\s<>\"'\)]+)?)(?!>)"
        content = re.sub(img_pattern, r"<\1>", content, flags=re.IGNORECASE)

        chunks = self.split_content(content, max_chunk_len=self.max_len)
        first_chunk = chunks[0] if chunks else ""
        send_kwargs = {"content": first_chunk}

        if wav_bytes:
            # Audio backup (auto-compressed to MP3)
            if effective_backup_audio and self.backup_service:
                self.backup_service.backup_audio(wav_bytes, speaker_id, guild_id)

            # Write TTS audio to temporary file
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp.write(wav_bytes)
                tmp.flush()
                file_path = tmp.name

            def _cleanup_tmp(err=None):
                if err:
                    logger.warning("Audio playback error: %s", err)
                try:
                    if os.path.exists(file_path):
                        os.unlink(file_path)
                except Exception:
                    pass

            played_in_vc = False
            if voice_client and voice_client.is_connected():
                audio_source = discord.FFmpegPCMAudio(file_path)
                if voice_client.is_playing():
                    voice_client.stop()
                voice_client.play(audio_source, after=_cleanup_tmp)
                played_in_vc = True

            audio_file = None
            if attach_audio_file:
                audio_file = discord.File(file_path, filename="response.wav")
        else:
            audio_file = None
            if attach_audio_file:
                logger.info("VoiceVox audio not available; sending text-only response.")

        all_files: list[discord.File] = []
        if audio_file:
            all_files.append(audio_file)
        if image_files:
            all_files.extend(image_files)
        if extra_files:
            all_files.extend(extra_files)

        if all_files:
            send_kwargs["files"] = all_files

        try:
            await interaction.followup.send(**send_kwargs)
            for extra_chunk in chunks[1:]:
                if extra_chunk.strip():
                    await interaction.followup.send(content=extra_chunk)
        finally:
            if audio_file is not None:
                audio_file.close()
            for f in image_files:
                try:
                    f.close()
                except Exception:
                    pass
            if extra_files:
                for ef in extra_files:
                    try:
                        ef.close()
                    except Exception:
                        pass

        if wav_bytes and not played_in_vc:
            _cleanup_tmp()

