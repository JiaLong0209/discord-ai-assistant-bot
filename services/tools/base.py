from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict


class BaseTool(ABC):
    """Abstract Command interface for tools invokable by AI or user slash commands."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique identifier for the tool (e.g., 'web_search')."""
        ...

    @property
    @abstractmethod
    def description(self) -> str:
        """Detailed description informing the LLM when and how to call this tool."""
        ...

    @property
    @abstractmethod
    def parameters_schema(self) -> Dict[str, Any]:
        """JSON Schema format describing input parameters."""
        ...

    @abstractmethod
    async def execute(self, **kwargs: Any) -> str:
        """Execute the tool asynchronously and return a structured text result."""
        ...

    ALLOWED_SCHEMA_FIELDS = {
        "type", "format", "description", "nullable", "enum",
        "items", "max_items", "min_items", "properties", "required"
    }

    @classmethod
    def _sanitize_schema(cls, schema: Dict[str, Any]) -> Dict[str, Any]:
        """Recursively strip unsupported JSON Schema fields (like 'default') for Gemini protobuf Schema."""
        if not isinstance(schema, dict):
            return schema
        cleaned: Dict[str, Any] = {}
        for k, v in schema.items():
            if k in cls.ALLOWED_SCHEMA_FIELDS:
                if k == "properties" and isinstance(v, dict):
                    cleaned[k] = {pk: cls._sanitize_schema(pv) for pk, pv in v.items()}
                elif k == "items" and isinstance(v, dict):
                    cleaned[k] = cls._sanitize_schema(v)
                else:
                    cleaned[k] = v
        return cleaned

    def to_gemini_declaration(self) -> Dict[str, Any]:
        """Convert the tool definition into Google Gemini FunctionDeclaration schema."""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self._sanitize_schema(self.parameters_schema),
        }

