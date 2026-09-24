"""OpenAI-compatible adapter using Structured Outputs (json_schema, strict mode).

Also used for Google Gemini through Google's OpenAI-compatible endpoint (``LLM_PROVIDER=gemini``),
and for any other OpenAI-compatible server via ``OPENAI_BASE_URL``.

If a server rejects ``json_schema`` response formats, the call is retried once in plain JSON
mode with the schema in the instructions. Either way the answer is re-validated with Pydantic
by the caller, so a looser mode never lets malformed data through.
"""
from __future__ import annotations

import json

from .base import ProviderError, ProviderResponse

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


class OpenAIProvider:
    name = "openai"

    def __init__(self, model: str, api_key: str | None = None, client=None, base_url: str | None = None,
                 name: str = "openai", key_env: str = "OPENAI_API_KEY"):
        self.name = name
        # Compatibility layers may silently ignore response_format; stating the schema in the
        # instructions too keeps the output parseable there.
        self.schema_in_prompt = bool(base_url) or name != "openai"
        if not model:
            raise ProviderError("config", f"LLM_MODEL is not set (a current {name} model id).")
        self.model = model
        if client is None:
            try:
                import openai
            except ImportError as exc:  # pragma: no cover
                raise ProviderError("config", "The 'openai' package is not installed.") from exc
            if not api_key:
                raise ProviderError("config", f"{key_env} is not set.")
            client = openai.OpenAI(api_key=api_key, base_url=base_url or None, max_retries=1)
        self.client = client

    def _create(self, messages, response_format, timeout):
        return self.client.chat.completions.create(
            model=self.model, messages=messages, response_format=response_format, timeout=timeout,
        )

    def extract_json(self, system_prompt: str, document_text: str, schema: dict, timeout: float) -> ProviderResponse:
        try:
            import openai

            timeout_errors: tuple = (openai.APITimeoutError,)
            bad_request: tuple = (openai.BadRequestError,)
            api_errors: tuple = (openai.OpenAIError,)
        except ImportError:  # pragma: no cover
            timeout_errors, bad_request, api_errors = (), (), ()
        user = {"role": "user", "content": f"<invoice_text>\n{document_text}\n</invoice_text>"}
        schema_note = "\n\nReturn ONLY a JSON object that matches this JSON schema:\n" + json.dumps(schema)
        if self.schema_in_prompt:
            system_prompt = system_prompt + schema_note
        strict = {"type": "json_schema", "json_schema": {"name": "invoice_fields", "strict": True, "schema": schema}}
        try:
            try:
                resp = self._create([{"role": "system", "content": system_prompt}, user], strict, timeout)
            except bad_request as exc:
                # Server doesn't support this schema format: fall back to JSON mode once.
                fallback_prompt = system_prompt if self.schema_in_prompt else system_prompt + schema_note
                try:
                    resp = self._create([{"role": "system", "content": fallback_prompt}, user],
                                        {"type": "json_object"}, timeout)
                except bad_request:
                    raise ProviderError("api_error", f"{self.name} rejected the request: {exc}") from exc
        except ProviderError:
            raise
        except TimeoutError as exc:
            raise ProviderError("timeout", f"{self.name} request timed out after {timeout}s") from exc
        except timeout_errors as exc:
            raise ProviderError("timeout", f"{self.name} request timed out after {timeout}s") from exc
        except api_errors as exc:
            raise ProviderError("api_error", f"{self.name} API error: {type(exc).__name__}: {exc}") from exc

        choice = resp.choices[0]
        if getattr(choice.message, "refusal", None):
            raise ProviderError("refusal", f"The model refused: {choice.message.refusal}")
        usage = getattr(resp, "usage", None)
        return ProviderResponse(
            text=choice.message.content or "",
            model=getattr(resp, "model", self.model),
            input_tokens=getattr(usage, "prompt_tokens", None),
            output_tokens=getattr(usage, "completion_tokens", None),
        )
