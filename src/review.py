"""Human review workflow (UI-agnostic so it can be tested without Streamlit).

Rules enforced here:
* Approval needs: a reviewer confirmation that the original document was inspected, no
  error-severity warnings on the *reviewed* values, and explicit acknowledgement of warnings.
* Every action appends a ReviewRevision; nothing is updated in place. The AI's original
  extraction is stored separately and never modified.
* An approved record is a locked snapshot. Changing it requires "reopen" (new revision).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from .config import Settings
from .models import (
    FIELD_NAMES,
    DocumentStatus,
    Evidence,
    FieldChange,
    InvoiceValues,
    RawExtraction,
    ReviewRevision,
    UploadedDocument,
    ValidationWarning,
    check_transition,
)
from .normalize import parse_values
from .storage import Store
from .validate import blocking, needs_ack, validate_values

CARRY_OVER_CODES = {"ocr_quality", "text_truncated"}


class ReviewError(ValueError):
    def __init__(self, message: str, warnings: list[ValidationWarning] | None = None):
        super().__init__(message)
        self.warnings = warnings or []


@dataclass
class ReviewState:
    document: UploadedDocument
    extraction: dict | None
    ai_values: InvoiceValues | None
    evidence: dict[str, Evidence]
    current_values: InvoiceValues
    latest_review: ReviewRevision | None
    warnings: list[ValidationWarning]
    history: list[ReviewRevision] = field(default_factory=list)


def load_state(store: Store, doc_id: str) -> ReviewState:
    doc = store.get_document(doc_id)
    if doc is None:
        raise KeyError(doc_id)
    ext = store.latest_extraction(doc_id)
    ai_values = None
    evidence: dict[str, Evidence] = {}
    if ext and ext.get("normalized_json"):
        ai_values = InvoiceValues(**json.loads(ext["normalized_json"]))
    if ext and ext.get("raw_json"):
        evidence = RawExtraction.model_validate_json(ext["raw_json"]).evidence_map()
    history = store.list_reviews(doc_id)
    ext_id = ext["id"] if ext else None
    relevant = [r for r in history if r.extraction_id == ext_id]
    latest = relevant[-1] if relevant else None
    current = latest.values if latest else (ai_values or InvoiceValues())
    warnings = store.get_warnings(doc_id, "review") if latest else store.get_warnings(doc_id, "extraction")
    return ReviewState(doc, ext, ai_values, evidence, current, latest, warnings, history)


def diff_vs_ai(ai: InvoiceValues | None, reviewed: InvoiceValues) -> dict[str, FieldChange]:
    a = (ai or InvoiceValues()).to_json_dict()
    r = reviewed.to_json_dict()
    return {k: FieldChange(original=a[k], corrected=r[k]) for k in FIELD_NAMES if a[k] != r[k]}


def review_warnings(store: Store, settings: Settings, state: ReviewState, values: InvoiceValues) -> list[ValidationWarning]:
    """Validate reviewed values. Evidence checks apply only to fields still equal to the AI value."""
    pages = store.get_pages(state.document.id)
    unchanged = [k for k in FIELD_NAMES if k not in diff_vs_ai(state.ai_values, values)] if state.ai_values else []
    carried = [w for w in store.get_warnings(state.document.id, "extraction") if w.code in CARRY_OVER_CODES]
    return carried + validate_values(
        values,
        page_texts={p.page_number: p.text for p in pages},
        evidence=state.evidence,
        evidence_fields=unchanged,
        duplicate_lookup=lambda v, n: store.find_approved_duplicates(v, n, exclude_doc_id=state.document.id),
        supported_currencies=settings.supported_currencies,
        tolerance=settings.amount_tolerance,
    )


def _parse_form(form: dict[str, str | None]) -> InvoiceValues:
    values, errors = parse_values(form)
    if errors:
        raise ReviewError("Some values could not be read. Fix them and try again.", errors)
    return values


def _record(store: Store, state: ReviewState, action: str, values: InvoiceValues, warnings,
            reason: str | None, reviewer: str, acknowledged: list[str] | None = None) -> ReviewRevision:
    rev = store.add_review(ReviewRevision(
        document_id=state.document.id, revision=0, action=action,  # revision assigned by the store
        extraction_id=state.extraction["id"] if state.extraction else None,
        values=values, changes=diff_vs_ai(state.ai_values, values),
        acknowledged_warnings=acknowledged or [], reason=(reason or "").strip() or None, reviewer=reviewer,
    ))
    store.replace_warnings(state.document.id, "review", warnings, review_id=rev.id)
    return rev


def save_correction(store: Store, settings: Settings, doc_id: str, form: dict[str, str | None],
                    reason: str | None = None, reviewer: str = "local-user") -> tuple[ReviewRevision, list[ValidationWarning]]:
    """Save edited values as a new revision (status stays review_required)."""
    state = load_state(store, doc_id)
    status = state.document.status
    if status not in (DocumentStatus.REVIEW_REQUIRED, DocumentStatus.FAILED):
        raise ReviewError(f"Cannot edit a document with status '{status.value}'. Reopen it first.")
    values = _parse_form(form)
    warnings = review_warnings(store, settings, state, values)
    action = "manual_entry" if status == DocumentStatus.FAILED else "save"
    check_transition(status, DocumentStatus.REVIEW_REQUIRED)
    rev = _record(store, state, action, values, warnings, reason, reviewer)
    store.set_status(doc_id, DocumentStatus.REVIEW_REQUIRED)
    return rev, warnings


def approve(store: Store, settings: Settings, doc_id: str, form: dict[str, str | None], *,
            inspected_original: bool, acknowledge_warnings: bool, reason: str | None = None,
            reviewer: str = "local-user") -> ReviewRevision:
    state = load_state(store, doc_id)
    check_transition(state.document.status, DocumentStatus.APPROVED)  # e.g. failed -> approved is refused
    if not inspected_original:
        raise ReviewError("Confirm that you compared the values with the original document before approving.")
    values = _parse_form(form)
    warnings = review_warnings(store, settings, state, values)
    errors = blocking(warnings)
    if errors:
        # Record the attempt's findings so the UI shows them, but do not approve.
        store.replace_warnings(doc_id, "review", warnings)
        raise ReviewError("Approval blocked: correct the highlighted problems or reject the invoice.", errors)
    acks = needs_ack(warnings)
    if acks and not acknowledge_warnings:
        raise ReviewError("Tick the box confirming you checked the warnings before approving.", acks)
    rev = _record(store, state, "approve", values, warnings, reason, reviewer, [w.code for w in acks])
    store.set_status(doc_id, DocumentStatus.APPROVED)
    return rev


def reject(store: Store, settings: Settings, doc_id: str, reason: str, form: dict[str, str | None] | None = None,
           reviewer: str = "local-user") -> ReviewRevision:
    if not (reason or "").strip():
        raise ReviewError("Give a reason for rejecting.")
    state = load_state(store, doc_id)
    check_transition(state.document.status, DocumentStatus.REJECTED)
    try:
        values = _parse_form(form) if form is not None else state.current_values
    except ReviewError:
        values = state.current_values  # rejecting doesn't require readable values
    rev = _record(store, state, "reject", values, state.warnings, reason, reviewer)
    store.set_status(doc_id, DocumentStatus.REJECTED)
    return rev


def reopen(store: Store, settings: Settings, doc_id: str, reason: str, reviewer: str = "local-user") -> ReviewRevision:
    """Move an approved/rejected document back to review. The approved revision stays in history."""
    if not (reason or "").strip():
        raise ReviewError("Give a reason for reopening.")
    state = load_state(store, doc_id)
    check_transition(state.document.status, DocumentStatus.REVIEW_REQUIRED)
    if state.document.status not in (DocumentStatus.APPROVED, DocumentStatus.REJECTED):
        raise ReviewError("Only approved or rejected documents can be reopened.")
    # Re-validate so e.g. duplicate checks reflect other records approved since.
    warnings = review_warnings(store, settings, state, state.current_values)
    rev = _record(store, state, "reopen", state.current_values, warnings, reason, reviewer)
    store.set_status(doc_id, DocumentStatus.REVIEW_REQUIRED)
    return rev
