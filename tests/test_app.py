"""Smoke tests of the Streamlit UI using Streamlit's headless AppTest runner."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture
def demo_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setenv("LLM_PROVIDER", "rules")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "shared"))  # must NOT be used in demo mode
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    return tmp_path


def test_every_page_renders_without_errors(demo_env):
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    for page in ["Review", "Records & export", "Evaluation", "Upload"]:
        at.sidebar.radio[0].set_value(page).run()
        assert not at.exception, page


def test_demo_sample_is_processed_in_a_private_sandbox(demo_env):
    at = AppTest.from_file(APP, default_timeout=60).run()
    sandbox = Path(at.session_state["sandbox"])
    assert str(sandbox).startswith(str(demo_env / "tmp"))
    process = next(b for b in at.button if b.label == "Process invoice")
    process.click().run()
    assert not at.exception
    assert any("A person must review" in s.value for s in at.success)
    assert (sandbox / "invoices.db").exists()
    assert not (demo_env / "shared" / "invoices.db").exists()  # nothing written to the shared data dir


def test_demo_falls_back_to_offline_extractor_when_llm_unavailable(demo_env, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_MODEL", "gemini-test")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)  # guarantees the LLM call fails
    at = AppTest.from_file(APP, default_timeout=60).run()
    next(b for b in at.button if b.label == "Process invoice").click().run()
    assert not at.exception
    assert any("A person must review" in s.value for s in at.success)
    from src.storage import Store

    store = Store(Path(at.session_state["sandbox"]) / "invoices.db")
    [doc] = store.list_documents()
    attempts = store.list_extractions(doc.id)
    assert [a["provider"] for a in attempts] == ["gemini", "rules"]
    assert attempts[0]["ok"] == 0 and attempts[1]["ok"] == 1
