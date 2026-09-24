"""Orchestrates: upload -> read text -> extract -> validate -> review_required.

Every document ends in ``review_required`` (a person must approve) or ``failed``.
Nothing in this module can approve a document.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from .config import Settings
from .extract import extract_invoice
from .ingest import check_upload, store_upload
from .models import DocumentStatus as S
from .models import ExtractionMeta, ExtractionOutcome, UploadedDocument, ValidationWarning
from .normalize import normalize_extraction
from .ocr import OCRFunc, document_text_for_llm, read_document_text
from .providers.base import LLMProvider
from .storage import Store
from .validate import validate_values


@dataclass
class IngestResult:
    document: UploadedDocument
    duplicate_of_existing: bool


def ingest_bytes(store: Store, settings: Settings, data: bytes, filename: str) -> IngestResult:
    """Check and store an upload. Raises ingest.UploadError for bad files.

    An exact byte-for-byte duplicate (same SHA-256) returns the existing document instead of a new one.
    """
    checked = check_upload(data, filename, settings)
    existing = store.find_by_hash(checked.sha256)
    if existing:
        return IngestResult(existing, True)
    doc = store_upload(data, filename, checked, settings)
    store.insert_document(doc)
    return IngestResult(doc, False)


def process_document(
    store: Store,
    settings: Settings,
    doc_id: str,
    provider: LLMProvider | None = None,
    ocr: OCRFunc | None = None,
) -> S:
    doc = store.get_document(doc_id)
    if doc is None:
        raise KeyError(doc_id)
    store.replace_warnings(doc_id, "review", [])  # stale review findings don't apply to a new extraction

    # 1. read text -------------------------------------------------------------------------
    t0 = time.perf_counter()
    try:
        pages = read_document_text(doc.stored_path, doc.mime_type, settings, ocr=ocr)
    except Exception as exc:  # unreadable despite passing upload checks
        store.set_status(doc_id, S.FAILED, f"Could not read document text: {exc}")
        return S.FAILED
    store.save_pages(doc_id, pages, int((time.perf_counter() - t0) * 1000))
    store.set_status(doc_id, S.TEXT_READY)

    page_texts = {p.page_number: p.text for p in pages}
    text_warnings: list[ValidationWarning] = []
    for p in pages:
        if p.note:
            text_warnings.append(ValidationWarning(
                code="ocr_quality", field=None, severity="warning", message=f"Page {p.page_number}: {p.note}"))
    total_chars = sum(p.char_count for p in pages)

    # 2. too little text: do NOT send to the model; go straight to manual review ---------------
    if total_chars < settings.min_document_text_chars:
        outcome = ExtractionOutcome(
            ok=False, meta=ExtractionMeta(provider="none", prompt_version="-"), error_kind="skipped",
            error=f"Only {total_chars} readable characters found; extraction skipped.",
        )
        ext_id = store.add_extraction(doc_id, outcome, None)
        warnings = text_warnings + [ValidationWarning(
            code="insufficient_text", severity="error",
            message="Little or no readable text was found (blank page, poor scan, or OCR unavailable). "
                    "Enter the fields manually from the document, or reject it.",
        )]
        store.replace_warnings(doc_id, "extraction", warnings, extraction_id=ext_id)
        store.set_status(doc_id, S.REVIEW_REQUIRED)
        return S.REVIEW_REQUIRED

    # 3-4. structured extraction + deterministic validation ------------------------------------
    return _extract_and_validate(store, settings, doc_id, pages, provider, text_warnings)


def retry_document(store: Store, settings: Settings, doc_id: str, provider: LLMProvider | None = None,
                   ocr: OCRFunc | None = None) -> S:
    """Re-read and re-extract a failed or not-yet-approved document. The earlier extraction
    attempts stay in the database; approved documents must be reopened first."""
    return process_document(store, settings, doc_id, provider=provider, ocr=ocr)


def _extract_and_validate(store: Store, settings: Settings, doc_id: str, pages, provider,
                          text_warnings: list[ValidationWarning]) -> S:
    text, truncated = document_text_for_llm(pages, settings.max_llm_text_chars)
    outcome = extract_invoice(text, provider=provider, settings=settings)
    if not outcome.ok:
        ext_id = store.add_extraction(doc_id, outcome, None, truncated)
        store.replace_warnings(doc_id, "extraction", text_warnings + [ValidationWarning(
            code="extraction_failed", severity="error",
            message=f"Extraction failed ({outcome.error_kind}): {outcome.error}. Retry, or enter values manually.",
        )], extraction_id=ext_id)
        store.set_status(doc_id, S.FAILED, outcome.error)
        return S.FAILED
    values, parse_warnings = normalize_extraction(outcome.raw)
    ext_id = store.add_extraction(doc_id, outcome, values, truncated)
    store.set_status(doc_id, S.EXTRACTED)
    warnings = text_warnings + parse_warnings + validate_values(
        values, page_texts={p.page_number: p.text for p in pages}, evidence=outcome.raw.evidence_map(),
        duplicate_lookup=lambda v, n: store.find_approved_duplicates(v, n, exclude_doc_id=doc_id),
        supported_currencies=settings.supported_currencies, tolerance=settings.amount_tolerance,
    )
    if truncated:
        warnings.append(ValidationWarning(code="text_truncated", severity="warning",
                                          message="Document text was truncated before extraction."))
    store.replace_warnings(doc_id, "extraction", warnings, extraction_id=ext_id)
    # Manual review is required for every document, regardless of warnings.
    store.set_status(doc_id, S.REVIEW_REQUIRED)
    return S.REVIEW_REQUIRED
