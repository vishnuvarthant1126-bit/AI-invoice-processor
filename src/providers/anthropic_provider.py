"""Anthropic Claude adapter. Structured output is enforced with a forced tool call."""
from __future__ import annotations

import json

from .base import ProviderError, ProviderResponse

TOOL_NAME = "record_invoice_fields"


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, model: str, api_key: str | None = None, client=None):
        if not model:
            raise ProviderError("config", "LLM_MODEL is not set (e.g. a current Claude model id).")
        self.model = model
        if client is None:
            try:
                import anthropic
            except ImportError as exc:  # pragma: no cover
                raise ProviderError("config", "The 'anthropic' package is not installed.") from exc
            if not api_key:
                raise ProviderError("config", "ANTHROPIC_API_KEY is not set.")
            client = anthropic.Anthropic(api_key=api_key, max_retries=1)
        self.client = client

    def extract_json(self, system_prompt: str, document_text: str, schema: dict, timeout: float) -> ProviderResponse:
        try:
            import anthropic

            timeout_errors: tuple = (anthropic.APITimeoutError,)
            api_errors: tuple = (anthropic.APIError,)
        except ImportError:  # pragma: no cover
            timeout_errors, api_errors = (), ()
        try:
            msg = self.client.messages.create(
                model=self.model,
                max_tokens=1500,
                system=system_prompt,
                tools=[{
                    "name": TOOL_NAME,
                    "description": "Record the invoice fields found in the document text.",
                    "input_schema": schema,
                }],
                tool_choice={"type": "tool", "name": TOOL_NAME},
                messages=[{"role": "user", "content": f"<invoice_text>\n{document_text}\n</invoice_text>"}],
                timeout=timeout,
            )
        except TimeoutError as exc:
            raise ProviderError("timeout", f"Anthropic request timed out after {timeout}s") from exc
        except timeout_errors as exc:
            raise ProviderError("timeout", f"Anthropic request timed out after {timeout}s") from exc
        except api_errors as exc:
            raise ProviderError("api_error", f"Anthropic API error: {type(exc).__name__}: {exc}") from exc

        if getattr(msg, "stop_reason", None) == "refusal":
            raise ProviderError("refusal", "The model declined to process this document.")
        tool_input = next(
            (b.input for b in msg.content if getattr(b, "type", None) == "tool_use"), None
        )
        usage = getattr(msg, "usage", None)
        if tool_input is None:
            text = "".join(getattr(b, "text", "") for b in msg.content)
        else:
            text = json.dumps(tool_input)
        return ProviderResponse(
            text=text,
            model=getattr(msg, "model", self.model),
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
        )
