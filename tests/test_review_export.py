import csv
import io
import json

import pytest

from src.export import COLUMNS, escape_cell, export_csv
from src.models import DocumentStatus, InvalidTransition
from src.pipeline import ingest_bytes, process_document
from src.review import ReviewError, approve, load_state, reject, reopen, save_correction
from src.storage import Store

from .conftest import FakeProvider, field, good_payload, make_text_pdf


def upload(store, settings, payload, lines=None, name="inv.pdf"):
    kwargs = {"lines": lines} if lines else {}
    res = ingest_bytes(store, settings, make_text_pdf(**kwargs), name)
    process_document(store, settings, res.document.id, provider=FakeProvider(payload))
    return res.document.id


def form_from(state, **kw):
    f = state.current_values.as_strings()
    f.update(kw)
    return f


def test_misread_total_is_warned_corrected_approved_and_persisted(store, settings):
    # The model misreads the total as 2860 (the build-guide example)
    doc_id = upload(store, settings, good_payload(total=field("2860.00", "Total USD 2,360.00")))
    state = load_state(store, doc_id)
    assert state.document.status == DocumentStatus.REVIEW_REQUIRED
    assert "arithmetic_mismatch" in {w.code for w in state.warnings}

    # Approval is blocked while the mismatch remains
    with pytest.raises(ReviewError) as e:
        approve(store, settings, doc_id, form_from(state), inspected_original=True, acknowledge_warnings=True)
    assert "arithmetic_mismatch" in {w.code for w in e.value.warnings}

    # Must confirm the original document was inspected
    fixed = form_from(state, total="2,360.00")
    with pytest.raises(ReviewError, match="compared"):
        approve(store, settings, doc_id, fixed, inspected_original=False, acknowledge_warnings=True)

    rev = approve(store, settings, doc_id, fixed, inspected_original=True, acknowledge_warnings=False,
                  reason="OCR/model misread total")
    assert rev.changes["total"].original == "2860.00" and rev.changes["total"].corrected == "2360.00"

    # "Restart": a fresh Store on the same database file sees everything
    fresh = Store(settings.db_path)
    s2 = load_state(fresh, doc_id)
    assert s2.document.status == DocumentStatus.APPROVED
    assert str(s2.current_values.total) == "2360.00"
    assert str(s2.ai_values.total) == "2860.00"  # original AI value preserved
    raw = json.loads(fresh.latest_extraction(doc_id)["raw_json"])
    assert raw["total"]["value"] == "2860.00"
    [rec] = fresh.approved_records()
    assert rec.corrected_fields == ["total"]


def test_warnings_require_acknowledgement(store, settings):
    doc_id = upload(store, settings, good_payload(tax={"value": None, "evidence": None, "page": None}))
    state = load_state(store, doc_id)
    with pytest.raises(ReviewError, match="checked the warnings"):
        approve(store, settings, doc_id, form_from(state), inspected_original=True, acknowledge_warnings=False)
    rev = approve(store, settings, doc_id, form_from(state), inspected_original=True, acknowledge_warnings=True)
    assert "missing_field" in rev.acknowledged_warnings


def test_missing_fields_cannot_be_approved_until_entered(store, settings):
    doc_id = upload(store, settings, good_payload(invoice_number={"value": None, "evidence": None, "page": None}))
    state = load_state(store, doc_id)
    assert state.current_values.invoice_number is None  # never invented
    with pytest.raises(ReviewError):
        approve(store, settings, doc_id, form_from(state), inspected_original=True, acknowledge_warnings=True)
    approve(store, settings, doc_id, form_from(state, invoice_number="INV-1001"),
            inspected_original=True, acknowledge_warnings=True)


def test_unparseable_reviewer_input_is_refused(store, settings):
    doc_id = upload(store, settings, good_payload())
    state = load_state(store, doc_id)
    with pytest.raises(ReviewError) as e:
        save_correction(store, settings, doc_id, form_from(state, total="two thousand"))
    assert e.value.warnings[0].field == "total"
    assert store.list_reviews(doc_id) == []


def test_approved_snapshot_is_locked_and_reopen_keeps_history(store, settings):
    doc_id = upload(store, settings, good_payload())
    state = load_state(store, doc_id)
    approve(store, settings, doc_id, form_from(state), inspected_original=True, acknowledge_warnings=True)
    with pytest.raises(ReviewError, match="Reopen"):
        save_correction(store, settings, doc_id, form_from(state, total="1"))
    with pytest.raises(ReviewError, match="reason"):
        reopen(store, settings, doc_id, "")
    reopen(store, settings, doc_id, "vendor asked for correction")
    assert store.get_document(doc_id).status == DocumentStatus.REVIEW_REQUIRED
    assert store.approved_records() == []  # not exported while reopened

    s2 = load_state(store, doc_id)
    save_correction(store, settings, doc_id, form_from(s2, invoice_number="INV-1001-A"), "corrected number")
    approve(store, settings, doc_id, form_from(load_state(store, doc_id)), inspected_original=True,
            acknowledge_warnings=True)
    history = store.list_reviews(doc_id)
    assert [r.action for r in history] == ["approve", "reopen", "save", "approve"]
    assert history[0].values.invoice_number == "INV-1001"  # first approval still recorded
    [rec] = store.approved_records()
    assert rec.revision == 4 and rec.values.invoice_number == "INV-1001-A"


def test_duplicate_of_approved_invoice_blocks_second_approval(store, settings):
    a = upload(store, settings, good_payload(), name="a.pdf")
    approve(store, settings, a, form_from(load_state(store, a)), inspected_original=True, acknowledge_warnings=True)
    lines = ["Acme Widgets Ltd", "Invoice No: INV-1001", "Invoice Date: 2026-03-12", "Total USD 2,360.00 copy"]
    b = upload(store, settings, good_payload(), lines=lines, name="b.pdf")
    state = load_state(store, b)
    assert "duplicate_invoice" in {w.code for w in state.warnings}
    with pytest.raises(ReviewError):
        approve(store, settings, b, form_from(state), inspected_original=True, acknowledge_warnings=True)
    reject(store, settings, b, "duplicate of a.pdf")
    assert store.get_document(b).status == DocumentStatus.REJECTED
    assert len(store.approved_records()) == 1


def test_reject_requires_reason_and_rejected_cannot_be_approved(store, settings):
    doc_id = upload(store, settings, good_payload())
    with pytest.raises(ReviewError):
        reject(store, settings, doc_id, " ")
    reject(store, settings, doc_id, "not our invoice")
    with pytest.raises(InvalidTransition):
        approve(store, settings, doc_id, form_from(load_state(store, doc_id)), inspected_original=True,
                acknowledge_warnings=True)


# ---------------------------------------------------------------- export
def test_export_contains_only_approved_records_with_escaping(store, settings):
    evil = good_payload(vendor=field("=HYPERLINK(\"http://x\")", "Acme Widgets Ltd"),
                        invoice_number=field("@INV-1001", "Invoice No: INV-1001"))
    approved = upload(store, settings, evil, name="approved.pdf")
    approve(store, settings, approved, form_from(load_state(store, approved)), inspected_original=True,
            acknowledge_warnings=True)
    lines = ["Other Co Ltd", "Invoice No: X-2", "Invoice Date: 2026-03-12", "Total USD 5.00"]
    pending = upload(store, settings, good_payload(vendor=field("Other Co Ltd")), lines=lines, name="pending.pdf")

    text = export_csv(store.approved_records())
    rows = list(csv.DictReader(io.StringIO(text)))
    assert list(rows[0].keys()) == COLUMNS
    assert len(rows) == 1 and rows[0]["filename"] == "approved.pdf"
    assert rows[0]["vendor"] == "'=HYPERLINK(\"http://x\")"
    assert rows[0]["invoice_number"] == "'@INV-1001"
    assert rows[0]["total"] == "2360.00" and rows[0]["invoice_date"] == "2026-03-12"
    assert pending not in text


@pytest.mark.parametrize("value,expected", [
    ("=1+1", "'=1+1"), ("+44 20", "'+44 20"), ("-5", "'-5"), ("@SUM(A1)", "'@SUM(A1)"),
    ("\t=cmd", "'\t=cmd"), ("  =1", "'  =1"), ("Acme Ltd", "Acme Ltd"), ("", ""),
])
def test_escape_cell(value, expected):
    assert escape_cell(value) == expected
