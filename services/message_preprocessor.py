from __future__ import annotations

import re
from typing import List, Optional
import discord


class MessagePreprocessor:
    """Utility to normalize questions for AIResponder."""

    @staticmethod
    def format_with_reply(message: discord.Message) -> str:
        """Format message content, including reply context if present."""
        content = message.content or ""

        if message.reference and message.reference.resolved:
            replied_msg: discord.Message = message.reference.resolved
            replied_author = replied_msg.author.display_name
            replied_content = replied_msg.content or ""

            # Add reply images
            image_refs = MessagePreprocessor._extract_image_refs(replied_msg.attachments)
            if image_refs:
                replied_content = f"{replied_content} {' '.join(image_refs)}".strip()

            content = f"[reply: {replied_author}: {replied_content}] {content}"

        return content.strip()

    @staticmethod
    def _extract_image_refs(attachments: List[discord.Attachment]) -> List[str]:
        """Return markdown-style references for image attachments."""
        refs = []
        for attach in attachments:
            if attach.content_type and attach.content_type.startswith("image/"):
                refs.append(f" [Image] ")
        return refs

    @staticmethod
    def replace_mentions(message: discord.Message, content: str) -> str:
        """Replace user mentions with display names."""
        mention_map = {m.id: m.display_name for m in message.mentions}

        def repl(match):
            user_id = int(match.group(1))
            user_name = mention_map.get(user_id)
            return f"@{user_name}" if user_name else f"<@{user_id}>"

        return re.sub(r"<@&?(\d+)>", repl, content)

    @classmethod
    def normalize(cls, message: discord.Message) -> str:
        """Prepare question text (reply context + mentions)."""
        question = cls.format_with_reply(message)
        return cls.replace_mentions(message, question)

    @staticmethod
    def collect_images(message: discord.Message) -> list[discord.Attachment]:
        attachments = list(message.attachments) if hasattr(message, "attachments") else []
        if message.reference and hasattr(message.reference, "resolved") and hasattr(message.reference.resolved, "attachments"):
            attachments.extend(message.reference.resolved.attachments)
        return [a for a in attachments if a.content_type and a.content_type.startswith("image/")]

    @staticmethod
    def collect_midi(message: discord.Message) -> list[discord.Attachment]:
        """Collect all .mid or .midi attachments from message and replied message."""
        attachments = list(message.attachments) if hasattr(message, "attachments") else []
        if message.reference and hasattr(message.reference, "resolved") and hasattr(message.reference.resolved, "attachments"):
            attachments.extend(message.reference.resolved.attachments)

        midi_list: list[discord.Attachment] = []
        for a in attachments:
            fname = (getattr(a, "filename", "") or "").lower()
            ctype = (getattr(a, "content_type", "") or "").lower()
            if fname.endswith((".mid", ".midi")) or ctype in ("audio/midi", "audio/x-midi", "audio/mid"):
                midi_list.append(a)
        return midi_list

    @staticmethod
    def collect_audio(message: discord.Message) -> list[discord.Attachment]:
        """Collect all audio attachments (.mp3, .wav, .m4a, .flac, .ogg, etc.) from message and replied message."""
        attachments = list(message.attachments) if hasattr(message, "attachments") else []
        if message.reference and hasattr(message.reference, "resolved") and hasattr(message.reference.resolved, "attachments"):
            attachments.extend(message.reference.resolved.attachments)

        audio_list: list[discord.Attachment] = []
        audio_exts = (".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac", ".wma", ".opus")
        for a in attachments:
            fname = (getattr(a, "filename", "") or "").lower()
            ctype = (getattr(a, "content_type", "") or "").lower()
            # Do not include MIDI files in general audio collection
            if fname.endswith((".mid", ".midi")) or ctype in ("audio/midi", "audio/x-midi", "audio/mid"):
                continue
            if fname.endswith(audio_exts) or ctype.startswith("audio/"):
                audio_list.append(a)
        return audio_list

    @staticmethod
    def extract_youtube_url(text: str) -> Optional[str]:
        """Extract the first YouTube URL from text if present."""
        if not text or not isinstance(text, str):
            return None
        pattern = r"https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?[^\s<>\"']*v=|shorts/)|youtu\.be/)[a-zA-Z0-9_-]{11}(?:[^\s<>\"']*)?"
        match = re.search(pattern, text)
        return match.group(0) if match else None

