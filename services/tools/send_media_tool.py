from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from .base import BaseTool

logger = logging.getLogger(__name__)


class SendMediaTool(BaseTool):
    """Tool for retrieving and sending previously generated or downloaded media files (MIDI, audio, video, image) as Discord attachments."""

    def __init__(self, temp_media_service: Optional[Any] = None) -> None:
        self.temp_media_service = temp_media_service
        self.last_generated_files: List[Tuple[str, bytes]] = []

    @property
    def name(self) -> str:
        return "send_media"

    @property
    def description(self) -> str:
        return (
            "Retrieve and attach a previously generated, transcribed, or downloaded media file "
            "(such as MIDI .mid, audio .mp3, video .mp4, or image) as a real Discord file attachment. "
            "You MUST call this tool whenever the user asks for the file, downloads, or asks to resend a file "
            "(e.g. 'give me the midi file', 'give me the midi file of that song', '傳給我那個 MIDI 檔', "
            "'send me the audio', '傳給我啦', '把剛才的檔案給我', '下載檔案', '給我midi'). "
            "NEVER invent or hallucinate fake 'sandbox:/' or file URLs in plain text!"
        )

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "media_type": {
                    "type": "string",
                    "description": "Type of media to retrieve: 'midi', 'audio', 'video', 'image', or 'latest'. Defaults to 'midi'.",
                    "enum": ["midi", "audio", "video", "image", "latest"]
                },
                "filename": {
                    "type": "string",
                    "description": "Optional specific filename or keyword of the song/track to retrieve (e.g. '雨宿のゴシック', 'quantized.mid')."
                },
                "guild_id": {
                    "type": "integer",
                    "description": "Discord server/guild ID."
                }
            },
            "required": []
        }

    async def execute(self, **kwargs: Any) -> str:
        guild_id = kwargs.get("guild_id")
        temp_service = kwargs.get("temp_media_service") or self.temp_media_service
        media_type = kwargs.get("media_type") or "midi"
        filename = kwargs.get("filename") or kwargs.get("file_name") or kwargs.get("query")

        if not temp_service:
            return "Error: Temporary media service is unavailable to retrieve files."

        if not guild_id:
            return "Error: No guild_id provided to locate cached media."

        media_res = temp_service.get_latest_media(guild_id, media_type=media_type, filename=filename)
        if not media_res:
            return (
                f"Error: No cached media of type '{media_type}' found for this server. "
                "Please generate, transcribe, or download the media first."
            )

        res_filename, file_bytes, meta = media_res
        self.last_generated_files = [(res_filename, file_bytes)]
        size_kb = len(file_bytes) / 1024

        logger.info(
            "SendMediaTool: attached %s (%.1f KB) for guild %s",
            res_filename, size_kb, guild_id
        )

        return (
            f"Successfully retrieved '{res_filename}' ({size_kb:.1f} KB) and attached it to the Discord message response! "
            f"Please notify the user in your character's voice that the file is attached to the message."
        )

