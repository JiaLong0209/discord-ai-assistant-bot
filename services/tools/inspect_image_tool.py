from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict, Optional

from .base import BaseTool

if TYPE_CHECKING:
    from services.providers.base import BaseAIProvider
    from services.temp_media_service import TempMediaService
    from .artifact_repository import ToolArtifactRepository

logger = logging.getLogger(__name__)


class InspectImageTool(BaseTool):
    """Tool for inspecting, describing, and answering questions about temporarily cached images in chat history."""

    def __init__(
        self,
        ai_provider: BaseAIProvider,
        temp_media_service: TempMediaService,
        artifact_repository: Optional[ToolArtifactRepository] = None,
    ) -> None:
        self.ai_provider = ai_provider
        self.temp_media_service = temp_media_service
        self.artifact_repository = artifact_repository

    @property
    def name(self) -> str:
        return "inspect_image"

    @property
    def description(self) -> str:
        return (
            "Inspect, describe, and answer questions about an image previously sent in this server's chat history. "
            "Use this tool whenever the user asks about an image sent earlier (e.g. '剛才那張圖片是什麼', 'what was in that photo', "
            "'who is in the picture sent earlier'), or asks specific questions about visual details, text/OCR, characters, "
            "or art style in a previously shared image."
        )

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "image_id": {
                    "type": "string",
                    "description": "The image ID (e.g. 'img_20261114_232001_1') or filename from chat history. Set to 'latest' or omit to inspect the most recent image.",
                },
                "question": {
                    "type": "string",
                    "description": "Specific question, detail to look for, or instruction for visual inspection (e.g. 'what is the character wearing?', 'read all text in the image').",
                },
            },
        }

    async def execute(self, **kwargs: Any) -> str:
        guild_id = kwargs.get("guild_id", 0)
        image_id = kwargs.get("image_id") or "latest"
        question = kwargs.get("question") or "Describe this image in detail and identify its key subjects, setting, and text."

        if not guild_id:
            return "Error: guild_id is required to locate cached images."

        img_tuple = self.temp_media_service.get_image(guild_id, image_id)
        if not img_tuple:
            available = self.temp_media_service.list_images(guild_id, limit=5)
            avail_str = ""
            if available:
                avail_lines = [f"- `{x.get('id')}`: {x.get('filename')} (by {x.get('author')})" for x in available]
                avail_str = "\nRecently cached images:\n" + "\n".join(avail_lines)
            return f"Error: No image found matching '{image_id}' in this server's temporary cache.{avail_str}"

        file_path, meta = img_tuple
        try:
            image_bytes = file_path.read_bytes()
            mime_type = meta.get("content_type", "image/png")
            desc = await self.ai_provider.describe_image(
                image_bytes=image_bytes,
                mime_type=mime_type,
                text=question
            )

            report = (
                f"### 🖼️ Image Inspection: `{meta.get('filename')}` (ID: `{meta.get('id')}`)\n"
                f"- **Sender**: {meta.get('author', 'Unknown')} in #{meta.get('channel', 'chat')}\n"
                f"- **Timestamp**: {meta.get('timestamp')}\n"
                f"- **Original User Message**: \"{meta.get('message_text', '')}\"\n\n"
                f"#### Visual Analysis Result:\n"
                f"{desc}"
            )

            repo = kwargs.get("artifact_repository") or self.artifact_repository
            if repo and guild_id:
                repo.save(guild_id, self.name, {"image_id": meta.get("id"), "question": question}, report)

            return report

        except Exception as exc:
            logger.exception("Failed to inspect temp image %s: %s", meta.get("id"), exc)
            return f"Error inspecting image '{meta.get('filename')}': {exc}"

