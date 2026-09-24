import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from src.extract import extract_invoice, get_provider, load_prompt
from src.models import DocumentStatus, InvalidTransition
from src.pipeline import ingest_bytes, process_document
from src.providers.anthropic_provider import AnthropicProvider
from src.providers.base import ProviderError, extraction_json_schema
from src.providers.openai_provider import OpenAIProvider
from src.review import ReviewError, approve, load_state, save_correction

from .conftest import FakeProvider, field, good_payload, make_text_pdf

TEXT = "=== Page 1 ===\nAcme Widgets Ltd\nInvoice No: INV-1001"


def test_prompt_is_versioned():
    version, body = load_prompt()
    assert version == "extraction-v1"
    assert "null" in body and "evidence" in body


def test_valid_output_parses_with_nulls_preserved(settings):
    payload = good_payload(tax={"value": None, "evidence": None, "page": None})
    out = extract_invoice(TEXT, provider=FakeProvider(payload), settings=settings)
    assert out.ok and out.raw.tax.value is None
    assert out.meta.prompt_version == "extraction-v1" and out.meta.model == "fake-1"
    assert out.meta.input_tokens == 1000


@pytest.mark.parametrize("text", [
    "not json at all",
    "[1, 2, 3]",
    json.dumps({**good_payload(), "approved": True}),              # extra key
    json.dumps({**good_payload(), "total": {"value": "1", "confidence": 0.99}}),  # extra nested key
    json.dumps({**good_payload(), "total": "2360.00"}),           # wrong shape
    '{"vendor": {"value": "Acme"',                                 # truncated
    "",
])
def test_malformed_output_is_a_failure_not_data(settings, text):
    out = extract_invoice(TEXT, provider=FakeProvider(text=text), settings=settings)
    assert not out.ok and out.raw is None and out.error_kind == "malformed"
    assert out.raw_response == text[:5000]


def test_code_fenced_json_is_accepted(settings):
    out = extract_invoice(TEXT, provider=FakeProvider(text="```json\n" + json.dumps(good_payload()) + "\n```"),
                          settings=settings)
    assert out.ok


@pytest.mark.parametrize("exc,kind", [
    (ProviderError("timeout", "timed out"), "timeout"),
    (TimeoutError("socket"), "timeout"),
    (ProviderError("api_error", "500"), "api_error"),
    (ProviderError("refusal", "no"), "refusal"),
    (ConnectionError("boom"), "api_error"),
])
def test_provider_errors_are_failures(settings, exc, kind):
    out = extract_invoice(TEXT, provider=FakeProvider(exc=exc), settings=settings)
    assert not out.ok and out.raw is None and out.error_kind == kind


def test_missing_configuration_is_reported(settings):
    from dataclasses import replace

    out = extract_invoice(TEXT, settings=replace(settings, llm_provider="anthropic", llm_model=""))
    assert not out.ok and out.error_kind == "config" and "LLM_MODEL" in out.error


def test_cost_only_when_prices_configured(settings):
    from dataclasses import replace

    out = extract_invoice(TEXT, provider=FakeProvider(good_payload()), settings=settings)
    assert out.meta.cost_usd is None
    priced = replace(settings, input_cost_per_mtok=Decimal("3"), output_cost_per_mtok=Decimal("15"))
    out = extract_invoice(TEXT, provider=FakeProvider(good_payload()), settings=priced)
    assert out.meta.cost_usd == Decimal("0.006000")  # 1000*3/1e6 + 200*15/1e6


def test_failed_extraction_cannot_be_approved(store, settings):
    res = ingest_bytes(store, settings, make_text_pdf(), "a.pdf")
    status = process_document(store, settings, res.document.id, provider=FakeProvider(text="garbage"))
    assert status == DocumentStatus.FAILED
    state = load_state(store, res.document.id)
    assert state.ai_values is None and state.current_values.total is None
    assert "extraction_failed" in {w.code for w in state.warnings}
    form = {"vendor": "Acme", "invoice_number": "1", "invoice_date": "2026-03-12", "currency": "USD",
            "subtotal": "1", "tax": "0", "total": "1"}
    with pytest.raises(InvalidTransition):
        approve(store, settings, res.document.id, form, inspected_original=True, acknowledge_warnings=True)
    # a person can still type the values in; that moves it to review, and only then approve
    save_correction(store, settings, res.document.id, form, "manual entry after failure")
    assert store.get_document(res.document.id).status == DocumentStatus.REVIEW_REQUIRED
    rev = approve(store, settings, res.document.id, form, inspected_original=True, acknowledge_warnings=True)
    assert rev.action == "approve"
    assert store.list_reviews(res.document.id)[0].action == "manual_entry"


def test_rules_provider_is_default_and_offline(settings):
    assert get_provider(settings).name == "rules"


# ---------------------------------------------------------------- adapters with fake SDK clients
def test_anthropic_adapter_forces_tool_and_reads_tool_input():
    captured = {}

    def create(**kw):
        captured.update(kw)
        return SimpleNamespace(
            stop_reason="tool_use", model="claude-test",
            content=[SimpleNamespace(type="tool_use", input=good_payload())],
            usage=SimpleNamespace(input_tokens=11, output_tokens=7),
        )

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    resp = AnthropicProvider("claude-test", client=client).extract_json("sys", "doc", extraction_json_schema(), 5)
    assert json.loads(resp.text)["total"]["value"] == "2360.00"
    assert captured["tool_choice"]["type"] == "tool" and captured["timeout"] == 5
    assert resp.input_tokens == 11


def test_anthropic_adapter_refusal():
    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: SimpleNamespace(
        stop_reason="refusal", content=[], usage=None, model="m")))
    with pytest.raises(ProviderError) as e:
        AnthropicProvider("m", client=client).extract_json("s", "d", {}, 1)
    assert e.value.kind == "refusal"


def test_anthropic_adapter_timeout():
    import anthropic

    # Build the SDK's timeout error without depending on its HTTP library's Request type.
    err = anthropic.APITimeoutError.__new__(anthropic.APITimeoutError)
    Exception.__init__(err, "Request timed out.")

    def create(**kw):
        raise err

    with pytest.raises(ProviderError) as e:
        AnthropicProvider("m", client=SimpleNamespace(messages=SimpleNamespace(create=create))).extract_json("s", "d", {}, 1)
    assert e.value.kind == "timeout"


def test_openai_adapter_uses_strict_json_schema():
    captured = {}

    def create(**kw):
        captured.update(kw)
        msg = SimpleNamespace(content=json.dumps(good_payload()), refusal=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)], model="gpt-test",
                               usage=SimpleNamespace(prompt_tokens=5, completion_tokens=3))

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    resp = OpenAIProvider("gpt-test", client=client).extract_json("s", "d", extraction_json_schema(), 5)
    assert captured["response_format"]["json_schema"]["strict"] is True
    assert resp.output_tokens == 3 and json.loads(resp.text)["vendor"]["value"] == "Acme Widgets Ltd"


def test_schema_requires_every_field_and_forbids_extras():
    s = extraction_json_schema()
    assert s["additionalProperties"] is False
    assert set(s["required"]) == {"vendor", "invoice_number", "invoice_date", "currency", "subtotal", "tax", "total"}
    assert s["properties"]["total"]["properties"]["value"]["type"] == ["string", "null"]


def test_rules_extractor_does_not_invent_bare_dollar_currency(settings):
    out = extract_invoice("=== Page 1 ===\nFoo Services Ltd\nInvoice No: A-1\nTotal $100.00",
                          provider=get_provider(settings), settings=settings)
    assert out.ok and out.raw.currency.value is None and out.raw.total.value == "100.00"


# ---------------------------------------------------------------- OpenAI-compatible servers (Gemini)
def _bad_request():
    import openai

    err = openai.BadRequestError.__new__(openai.BadRequestError)
    Exception.__init__(err, "response_format json_schema not supported")
    return err


def _openai_client(calls, fail_first_with=None):
    def create(**kw):
        calls.append(kw)
        if fail_first_with is not None and len(calls) == 1:
            raise fail_first_with
        msg = SimpleNamespace(content=json.dumps(good_payload()), refusal=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)], model="m", usage=None)

    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


def test_json_schema_rejection_falls_back_to_json_mode_once():
    calls = []
    p = OpenAIProvider("gemini-x", client=_openai_client(calls, _bad_request()), name="gemini")
    resp = p.extract_json("sys", "doc", extraction_json_schema(), 5)
    assert [c["response_format"]["type"] for c in calls] == ["json_schema", "json_object"]
    assert '"invoice_number"' in calls[1]["messages"][0]["content"]  # schema moved into instructions
    assert json.loads(resp.text)["total"]["value"] == "2360.00"


def test_gemini_provider_uses_google_openai_endpoint(settings, monkeypatch):
    from dataclasses import replace

    from src.providers.openai_provider import GEMINI_BASE_URL

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    p = get_provider(replace(settings, llm_provider="gemini", llm_model="gemini-test"))
    assert p.name == "gemini" and str(p.client.base_url).rstrip("/") == GEMINI_BASE_URL.rstrip("/")
    monkeypatch.delenv("GEMINI_API_KEY")
    out = extract_invoice(TEXT, settings=replace(settings, llm_provider="gemini", llm_model="gemini-test"))
    assert not out.ok and out.error_kind == "config" and "GEMINI_API_KEY" in out.error
