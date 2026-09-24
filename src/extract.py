"""Structured field extraction behind a provider adapter.

Public entry point: ``extract_invoice(document_text, provider=...) -> ExtractionOutcome``.
Any failure (timeout, API error, refusal, malformed JSON, schema violation) returns
``ok=False`` and ``raw=None`` - it is never turned into invoice values.
"""
from __future__ import annotations

import json
import re
import time
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from pydantic import ValidationError

from .config import PROJECT_ROOT, Settings, load_settings
from .models import ExtractionMeta, ExtractionOutcome, RawExtraction
from .providers.base import LLMProvider, ProviderError, extraction_json_schema

PROMPT_FILE = PROJECT_ROOT / "prompts" / "extraction_v1.md"


@lru_cache(maxsize=8)
def load_prompt(path: Path = PROMPT_FILE) -> tuple[str, str]:
    """Return (version, prompt body) from a prompt file with a small front-matter header."""
    text = Path(path).read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not m:
        raise ValueError(f"Prompt file {path} is missing its front-matter header")
    header, body = m.groups()
    version = re.search(r"^version:\s*(\S+)", header, re.M)
    if not version:
        raise ValueError(f"Prompt file {path} has no version")
    return version.group(1), body.strip()


def get_provider(settings: Settings | None = None) -> LLMProvider:
    """Build the provider selected by LLM_PROVIDER. Raises ProviderError('config') if misconfigured."""
    import os

    settings = settings or load_settings()
    name = settings.llm_provider
    if name == "anthropic":
        from .providers.anthropic_provider import AnthropicProvider

        return AnthropicProvider(settings.llm_model, os.getenv("ANTHROPIC_API_KEY"))
    if name == "openai":
        from .providers.openai_provider import OpenAIProvider

        return OpenAIProvider(settings.llm_model, os.getenv("OPENAI_API_KEY"),
                              base_url=os.getenv("OPENAI_BASE_URL") or None)
    if name == "gemini":
        from .providers.openai_provider import GEMINI_BASE_URL, OpenAIProvider

        return OpenAIProvider(settings.llm_model, os.getenv("GEMINI_API_KEY"), base_url=GEMINI_BASE_URL,
                              name="gemini", key_env="GEMINI_API_KEY")
    if name == "rules":
        from .providers.rules_provider import RulesProvider

        return RulesProvider()
    raise ProviderError("config", f"Unknown LLM_PROVIDER '{name}' (use anthropic, openai, gemini or rules)")


def _strip_code_fence(text: str) -> str:
    t = text.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", t, re.S)
    return m.group(1) if m else t


def estimate_cost(settings: Settings, input_tokens: int | None, output_tokens: int | None) -> Decimal | None:
    if input_tokens is None or output_tokens is None:
        return None
    if settings.input_cost_per_mtok is None or settings.output_cost_per_mtok is None:
        return None
    cost = (Decimal(input_tokens) * settings.input_cost_per_mtok
            + Decimal(output_tokens) * settings.output_cost_per_mtok) / Decimal(1_000_000)
    return cost.quantize(Decimal("0.000001"))


def extract_invoice(
    document_text: str,
    provider: LLMProvider | None = None,
    settings: Settings | None = None,
    prompt_path: Path = PROMPT_FILE,
) -> ExtractionOutcome:
    settings = settings or load_settings()
    version, prompt = load_prompt(prompt_path)
    started = time.perf_counter()

    def meta(**kw) -> ExtractionMeta:
        return ExtractionMeta(
            provider=getattr(provider, "name", settings.llm_provider),
            model=kw.pop("model", getattr(provider, "model", None)),
            prompt_version=version,
            duration_ms=int((time.perf_counter() - started) * 1000),
            **kw,
        )

    if provider is None:
        try:
            provider = get_provider(settings)
        except ProviderError as exc:
            return ExtractionOutcome(ok=False, meta=meta(), error_kind="config", error=str(exc))

    try:
        resp = provider.extract_json(prompt, document_text, extraction_json_schema(), settings.llm_timeout_seconds)
    except ProviderError as exc:
        return ExtractionOutcome(ok=False, meta=meta(), error_kind=exc.kind, error=str(exc))
    except TimeoutError as exc:
        return ExtractionOutcome(ok=False, meta=meta(), error_kind="timeout", error=f"Timed out: {exc}")
    except Exception as exc:  # any unexpected provider failure is a failed extraction, never data
        return ExtractionOutcome(ok=False, meta=meta(), error_kind="api_error",
                                 error=f"{type(exc).__name__}: {exc}")

    usage = dict(
        model=resp.model or getattr(provider, "model", None),
        input_tokens=resp.input_tokens,
        output_tokens=resp.output_tokens,
        cost_usd=estimate_cost(settings, resp.input_tokens, resp.output_tokens),
    )
    try:
        payload = json.loads(_strip_code_fence(resp.text or ""))
        if not isinstance(payload, dict):
            raise ValueError("top-level JSON value is not an object")
        raw = RawExtraction.model_validate(payload)
    except (ValueError, ValidationError) as exc:
        return ExtractionOutcome(
            ok=False, meta=meta(**usage), error_kind="malformed",
            error=f"Model output did not match the schema: {str(exc)[:500]}",
            raw_response=(resp.text or "")[:5000],
        )
    return ExtractionOutcome(ok=True, raw=raw, meta=meta(**usage), raw_response=(resp.text or "")[:5000])
