"""Typed data contract for the invoice pipeline.

Layers, from raw to final:
  UploadedDocument  - a stored file (never addressed by its original filename)
  PageText          - text per page + how it was obtained (embedded text or OCR)
  RawExtraction     - exactly what the extractor returned, validated for *shape* only
  InvoiceValues     - normalized, typed values (Decimal money, ISO date). Used both for the
                      AI's normalized values and for the reviewer's corrected values.
  ValidationWarning - deterministic rule findings
  ReviewRevision    - append-only history of reviewer actions (save / approve / reject / reopen)
  ApprovedRecord    - the locked snapshot exported to CSV

Missing values are always ``None`` - never an empty string, zero, or a guessed default.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

FIELD_NAMES: tuple[str, ...] = (
    "vendor",
    "invoice_number",
    "invoice_date",
    "currency",
    "subtotal",
    "tax",
    "total",
)
TEXT_FIELDS = ("vendor", "invoice_number")
AMOUNT_FIELDS = ("subtotal", "tax", "total")
REQUIRED_FIELDS = ("vendor", "invoice_number", "invoice_date", "currency", "total")


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


# --------------------------------------------------------------------------- status
class DocumentStatus(str, Enum):
    UPLOADED = "uploaded"
    TEXT_READY = "text_ready"
    EXTRACTED = "extracted"
    REVIEW_REQUIRED = "review_required"
    APPROVED = "approved"
    REJECTED = "rejected"
    FAILED = "failed"


S = DocumentStatus
ALLOWED_TRANSITIONS: dict[DocumentStatus, set[DocumentStatus]] = {
    S.UPLOADED: {S.TEXT_READY, S.REVIEW_REQUIRED, S.FAILED},
    # text_ready -> review_required happens when there is too little text to send to the LLM
    S.TEXT_READY: {S.EXTRACTED, S.REVIEW_REQUIRED, S.FAILED},
    S.EXTRACTED: {S.REVIEW_REQUIRED},
    # -> text_ready / failed happen when a not-yet-approved document is re-processed
    S.REVIEW_REQUIRED: {S.REVIEW_REQUIRED, S.APPROVED, S.REJECTED, S.TEXT_READY, S.FAILED},
    S.APPROVED: {S.REVIEW_REQUIRED},  # reopen
    S.REJECTED: {S.REVIEW_REQUIRED},  # reopen
    # A failed document can be retried or entered manually, but NEVER approved directly.
    S.FAILED: {S.TEXT_READY, S.REVIEW_REQUIRED, S.FAILED},
}


class InvalidTransition(ValueError):
    pass


def check_transition(current: DocumentStatus, new: DocumentStatus) -> None:
    if new not in ALLOWED_TRANSITIONS[current]:
        raise InvalidTransition(f"Status change {current.value} -> {new.value} is not allowed")


# --------------------------------------------------------------------------- documents
class UploadedDocument(BaseModel):
    id: str
    original_filename: str
    stored_path: str
    sha256: str
    mime_type: Literal["application/pdf", "image/png", "image/jpeg"]
    size_bytes: int
    page_count: int
    status: DocumentStatus = DocumentStatus.UPLOADED
    error: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class PageText(BaseModel):
    page_number: int  # 1-based
    method: Literal["embedded", "ocr", "none"]
    text: str
    char_count: int  # "usable" characters (letters/digits)
    ocr_confidence: float | None = None  # mean Tesseract word confidence, 0-100
    rotation_applied: int = 0
    note: str | None = None


# --------------------------------------------------------------------------- extraction
class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=300)
    page: int | None = None


class RawField(BaseModel):
    """One field as returned by the extractor. ``value`` is the raw string."""

    model_config = ConfigDict(extra="forbid")
    value: str | None = None
    evidence: str | None = None
    page: int | None = None

    @field_validator("value", "evidence", mode="before")
    @classmethod
    def _blank_to_none(cls, v):
        if v is None:
            return None
        if isinstance(v, (int, float, Decimal)):
            # Numbers are accepted but converted via str() so Decimal parsing stays exact.
            return str(v)
        if isinstance(v, str):
            v = v.strip()
            if v == "" or v.lower() in {"null", "none", "n/a", "unknown"}:
                return None
        return v


class RawExtraction(BaseModel):
    """Structure the LLM must return. Extra keys are rejected (malformed output)."""

    model_config = ConfigDict(extra="forbid")
    vendor: RawField = Field(default_factory=RawField)
    invoice_number: RawField = Field(default_factory=RawField)
    invoice_date: RawField = Field(default_factory=RawField)
    currency: RawField = Field(default_factory=RawField)
    subtotal: RawField = Field(default_factory=RawField)
    tax: RawField = Field(default_factory=RawField)
    total: RawField = Field(default_factory=RawField)

    def evidence_map(self) -> dict[str, Evidence]:
        out: dict[str, Evidence] = {}
        for name in FIELD_NAMES:
            f: RawField = getattr(self, name)
            if f.evidence:
                out[name] = Evidence(text=f.evidence[:300], page=f.page)
        return out


class ExtractionMeta(BaseModel):
    provider: str
    model: str | None = None
    prompt_version: str
    duration_ms: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: Decimal | None = None


class ExtractionOutcome(BaseModel):
    """Result of one extraction attempt. ``raw`` is None whenever ``ok`` is False."""

    ok: bool
    raw: RawExtraction | None = None
    meta: ExtractionMeta
    error_kind: Literal["timeout", "api_error", "malformed", "refusal", "config", "skipped"] | None = None
    error: str | None = None
    raw_response: str | None = None  # provider text, kept for debugging (not shown by default)


# --------------------------------------------------------------------------- values
class InvoiceValues(BaseModel):
    """Normalized invoice fields. Every field is optional; missing == None."""

    vendor: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    currency: str | None = None
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal | None = None

    def as_strings(self) -> dict[str, str | None]:
        out: dict[str, str | None] = {}
        for name in FIELD_NAMES:
            v = getattr(self, name)
            out[name] = None if v is None else (v.isoformat() if isinstance(v, date) else str(v))
        return out

    def to_json_dict(self) -> dict[str, str | None]:
        return self.as_strings()


# --------------------------------------------------------------------------- warnings
class ValidationWarning(BaseModel):
    code: str
    message: str
    field: str | None = None
    # error   -> blocks approval until corrected (reviewer may still reject)
    # warning -> reviewer must explicitly acknowledge before approving
    # info    -> shown, no action required
    severity: Literal["error", "warning", "info"] = "warning"


# --------------------------------------------------------------------------- review
ReviewAction = Literal["save", "approve", "reject", "reopen", "manual_entry"]


class FieldChange(BaseModel):
    original: str | None
    corrected: str | None


class ReviewRevision(BaseModel):
    id: int | None = None
    document_id: str
    revision: int
    action: ReviewAction
    extraction_id: int | None = None  # the extraction this review was based on
    values: InvoiceValues
    changes: dict[str, FieldChange] = Field(default_factory=dict)
    acknowledged_warnings: list[str] = Field(default_factory=list)
    reason: str | None = None
    reviewer: str = "local-user"
    created_at: datetime = Field(default_factory=utcnow)


class ApprovedRecord(BaseModel):
    document_id: str
    filename: str
    values: InvoiceValues
    revision: int
    reviewer: str
    approved_at: datetime
    corrected_fields: list[str] = Field(default_factory=list)
    extraction_provider: str | None = None
    extraction_model: str | None = None
    prompt_version: str | None = None
