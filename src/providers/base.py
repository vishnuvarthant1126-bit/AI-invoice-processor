"""Small adapter interface so the LLM vendor can be swapped without touching the pipeline."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from ..models import FIELD_NAMES

ErrorKind = Literal["timeout", "api_error", "refusal", "config"]


class ProviderError(RuntimeError):
    def __init__(self, kind: ErrorKind, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass
class ProviderResponse:
    text: str  # JSON text as returned by the provider
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class LLMProvider(Protocol):
    name: str
    model: str | None

    def extract_json(self, system_prompt: str, document_text: str, schema: dict, timeout: float) -> ProviderResponse:
        """Return the model's JSON answer. Raise ProviderError on timeout/API failure/refusal."""
        ...


def _field_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "value": {"type": ["string", "null"]},
            "evidence": {"type": ["string", "null"]},
            "page": {"type": ["integer", "null"]},
        },
        "required": ["value", "evidence", "page"],
        "additionalProperties": False,
    }


def extraction_json_schema() -> dict:
    """Strict JSON schema (compatible with OpenAI strict mode and Anthropic tool input)."""
    return {
        "type": "object",
        "properties": {name: _field_schema() for name in FIELD_NAMES},
        "required": list(FIELD_NAMES),
        "additionalProperties": False,
    }
