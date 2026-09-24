"""OpenAI adapter using Structured Outputs (json_schema, strict mode)."""
from __future__ import annotations

from .base import ProviderError, ProviderResponse


class OpenAIProvider:
    name = "openai"

    def __init__(self, model: str, api_key: str | None = None, client=None):
        if not model:
            raise ProviderError("config", "LLM_MODEL is not set (e.g. a current OpenAI model id).")
        self.model = model
        if client is None:
            try:
                import openai
            except ImportError as exc:  # pragma: no cover
                raise ProviderError("config", "The 'openai' package is not installed.") from exc
            if not api_key:
                raise ProviderError("config", "OPENAI_API_KEY is not set.")
            client = openai.OpenAI(api_key=api_key, max_retries=1)
        self.client = client

    def extract_json(self, system_prompt: str, document_text: str, schema: dict, timeout: float) -> ProviderResponse:
        try:
            import openai

            timeout_errors: tuple = (openai.APITimeoutError,)
            api_errors: tuple = (openai.OpenAIError,)
        except ImportError:  # pragma: no cover
            timeout_errors, api_errors = (), ()
        try:
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"<invoice_text>\n{document_text}\n</invoice_text>"},
                ],
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "invoice_fields", "strict": True, "schema": schema},
                },
                timeout=timeout,
            )
        except TimeoutError as exc:
            raise ProviderError("timeout", f"OpenAI request timed out after {timeout}s") from exc
        except timeout_errors as exc:
            raise ProviderError("timeout", f"OpenAI request timed out after {timeout}s") from exc
        except api_errors as exc:
            raise ProviderError("api_error", f"OpenAI API error: {type(exc).__name__}: {exc}") from exc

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
