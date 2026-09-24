"""SQLite persistence. File bytes live on disk under data/uploads; SQLite stores metadata.

Tables
  documents    one row per uploaded file (status, hash, stored path)
  pages        text per page and how it was obtained (embedded / ocr)
  extractions  every extraction attempt: provider, model, prompt version, raw JSON, timing, cost
  warnings     validation findings, per stage ("extraction" = on AI output, "review" = latest review)
  reviews      append-only reviewer history (save / approve / reject / reopen). Never updated.
"""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from .models import (
    ApprovedRecord,
    DocumentStatus,
    ExtractionOutcome,
    FieldChange,
    InvoiceValues,
    PageText,
    ReviewRevision,
    UploadedDocument,
    ValidationWarning,
    check_transition,
    utcnow,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    original_filename TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    sha256 TEXT NOT NULL UNIQUE,
    mime_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    page_count INTEGER NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pages (
    document_id TEXT NOT NULL REFERENCES documents(id),
    page_number INTEGER NOT NULL,
    method TEXT NOT NULL,
    text TEXT NOT NULL,
    char_count INTEGER NOT NULL,
    ocr_confidence REAL,
    rotation_applied INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    duration_ms INTEGER,
    PRIMARY KEY (document_id, page_number)
);
CREATE TABLE IF NOT EXISTS extractions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL REFERENCES documents(id),
    ok INTEGER NOT NULL,
    provider TEXT NOT NULL,
    model TEXT,
    prompt_version TEXT NOT NULL,
    raw_json TEXT,              -- validated RawExtraction (values + evidence), exactly as returned
    normalized_json TEXT,       -- parsed InvoiceValues derived from raw_json
    raw_response TEXT,          -- provider text (for debugging malformed output)
    error_kind TEXT,
    error TEXT,
    duration_ms INTEGER,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cost_usd TEXT,
    text_truncated INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS warnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL REFERENCES documents(id),
    stage TEXT NOT NULL,        -- extraction | review
    extraction_id INTEGER,
    review_id INTEGER,
    code TEXT NOT NULL,
    field TEXT,
    severity TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL REFERENCES documents(id),
    revision INTEGER NOT NULL,
    action TEXT NOT NULL,
    extraction_id INTEGER,
    values_json TEXT NOT NULL,
    changes_json TEXT NOT NULL,
    acknowledged_json TEXT NOT NULL,
    reason TEXT,
    reviewer TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (document_id, revision)
);
CREATE INDEX IF NOT EXISTS idx_reviews_doc ON reviews(document_id, revision);
CREATE INDEX IF NOT EXISTS idx_extractions_doc ON extractions(document_id, id);
"""


def _ts(dt: datetime | None = None) -> str:
    return (dt or utcnow()).isoformat()


def norm_key(s: str | None) -> str:
    return re.sub(r"\s+", " ", s or "").strip().casefold()


class Store:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        with self.connect() as con:
            con.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        fresh = not self.db_path.exists()  # e.g. deleted by scripts/reset_data.py while the app runs
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.db_path, timeout=10)
        if fresh:
            con.executescript(SCHEMA)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    # ------------------------------------------------------------------ documents
    def insert_document(self, doc: UploadedDocument) -> None:
        with self.connect() as con:
            con.execute(
                "INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (doc.id, doc.original_filename, doc.stored_path, doc.sha256, doc.mime_type, doc.size_bytes,
                 doc.page_count, doc.status.value, doc.error, _ts(doc.created_at), _ts(doc.updated_at)),
            )

    def _doc(self, row: sqlite3.Row | None) -> UploadedDocument | None:
        return None if row is None else UploadedDocument(**dict(row))

    def get_document(self, doc_id: str) -> UploadedDocument | None:
        with self.connect() as con:
            return self._doc(con.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone())

    def find_by_hash(self, sha256: str) -> UploadedDocument | None:
        with self.connect() as con:
            return self._doc(con.execute("SELECT * FROM documents WHERE sha256=?", (sha256,)).fetchone())

    def list_documents(self, statuses: list[DocumentStatus] | None = None) -> list[UploadedDocument]:
        sql, args = "SELECT * FROM documents", []
        if statuses:
            sql += f" WHERE status IN ({','.join('?' * len(statuses))})"
            args = [s.value for s in statuses]
        with self.connect() as con:
            return [self._doc(r) for r in con.execute(sql + " ORDER BY created_at DESC", args)]

    def set_status(self, doc_id: str, new: DocumentStatus, error: str | None = None) -> None:
        """Change status, enforcing ALLOWED_TRANSITIONS (raises InvalidTransition)."""
        with self.connect() as con:
            row = con.execute("SELECT status FROM documents WHERE id=?", (doc_id,)).fetchone()
            if row is None:
                raise KeyError(doc_id)
            check_transition(DocumentStatus(row["status"]), new)
            con.execute("UPDATE documents SET status=?, error=?, updated_at=? WHERE id=?",
                        (new.value, error, _ts(), doc_id))

    # ------------------------------------------------------------------ pages
    def save_pages(self, doc_id: str, pages: list[PageText], duration_ms: int | None = None) -> None:
        with self.connect() as con:
            con.execute("DELETE FROM pages WHERE document_id=?", (doc_id,))
            con.executemany(
                "INSERT INTO pages VALUES (?,?,?,?,?,?,?,?,?)",
                [(doc_id, p.page_number, p.method, p.text, p.char_count, p.ocr_confidence,
                  p.rotation_applied, p.note, duration_ms) for p in pages],
            )

    def get_pages(self, doc_id: str) -> list[PageText]:
        with self.connect() as con:
            rows = con.execute("SELECT * FROM pages WHERE document_id=? ORDER BY page_number", (doc_id,))
            return [PageText(**{k: r[k] for k in r.keys() if k not in ("document_id", "duration_ms")})
                    for r in rows]

    def text_duration_ms(self, doc_id: str) -> int | None:
        with self.connect() as con:
            r = con.execute("SELECT MAX(duration_ms) d FROM pages WHERE document_id=?", (doc_id,)).fetchone()
            return r["d"] if r else None

    # ------------------------------------------------------------------ extractions
    def add_extraction(self, doc_id: str, outcome: ExtractionOutcome, normalized: InvoiceValues | None,
                       text_truncated: bool = False) -> int:
        m = outcome.meta
        with self.connect() as con:
            cur = con.execute(
                """INSERT INTO extractions (document_id, ok, provider, model, prompt_version, raw_json,
                   normalized_json, raw_response, error_kind, error, duration_ms, input_tokens, output_tokens,
                   cost_usd, text_truncated, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (doc_id, int(outcome.ok), m.provider, m.model, m.prompt_version,
                 outcome.raw.model_dump_json() if outcome.raw else None,
                 json.dumps(normalized.to_json_dict()) if normalized else None,
                 outcome.raw_response, outcome.error_kind, outcome.error, m.duration_ms, m.input_tokens,
                 m.output_tokens, str(m.cost_usd) if m.cost_usd is not None else None, int(text_truncated),
                 _ts()),
            )
            return int(cur.lastrowid)

    def latest_extraction(self, doc_id: str) -> dict | None:
        with self.connect() as con:
            r = con.execute("SELECT * FROM extractions WHERE document_id=? ORDER BY id DESC LIMIT 1",
                            (doc_id,)).fetchone()
            return dict(r) if r else None

    def list_extractions(self, doc_id: str) -> list[dict]:
        with self.connect() as con:
            return [dict(r) for r in con.execute(
                "SELECT * FROM extractions WHERE document_id=? ORDER BY id", (doc_id,))]

    # ------------------------------------------------------------------ warnings
    def replace_warnings(self, doc_id: str, stage: str, warnings: list[ValidationWarning],
                         extraction_id: int | None = None, review_id: int | None = None) -> None:
        with self.connect() as con:
            con.execute("DELETE FROM warnings WHERE document_id=? AND stage=?", (doc_id, stage))
            con.executemany(
                "INSERT INTO warnings (document_id, stage, extraction_id, review_id, code, field, severity, "
                "message, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                [(doc_id, stage, extraction_id, review_id, w.code, w.field, w.severity, w.message, _ts())
                 for w in warnings],
            )

    def get_warnings(self, doc_id: str, stage: str) -> list[ValidationWarning]:
        with self.connect() as con:
            rows = con.execute("SELECT code, field, severity, message FROM warnings WHERE document_id=? "
                               "AND stage=? ORDER BY id", (doc_id, stage))
            return [ValidationWarning(**dict(r)) for r in rows]

    # ------------------------------------------------------------------ reviews (append-only)
    def add_review(self, rev: ReviewRevision) -> ReviewRevision:
        with self.connect() as con:
            r = con.execute("SELECT COALESCE(MAX(revision), 0) + 1 n FROM reviews WHERE document_id=?",
                            (rev.document_id,)).fetchone()
            rev = rev.model_copy(update={"revision": r["n"]})
            cur = con.execute(
                "INSERT INTO reviews (document_id, revision, action, extraction_id, values_json, changes_json, "
                "acknowledged_json, reason, reviewer, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (rev.document_id, rev.revision, rev.action, rev.extraction_id, json.dumps(rev.values.to_json_dict()),
                 json.dumps({k: v.model_dump() for k, v in rev.changes.items()}),
                 json.dumps(rev.acknowledged_warnings), rev.reason, rev.reviewer, _ts(rev.created_at)),
            )
            return rev.model_copy(update={"id": cur.lastrowid})

    @staticmethod
    def _rev(r: sqlite3.Row) -> ReviewRevision:
        return ReviewRevision(
            id=r["id"], document_id=r["document_id"], revision=r["revision"], action=r["action"],
            extraction_id=r["extraction_id"],
            values=InvoiceValues(**json.loads(r["values_json"])),
            changes={k: FieldChange(**v) for k, v in json.loads(r["changes_json"]).items()},
            acknowledged_warnings=json.loads(r["acknowledged_json"]), reason=r["reason"],
            reviewer=r["reviewer"], created_at=datetime.fromisoformat(r["created_at"]),
        )

    def list_reviews(self, doc_id: str) -> list[ReviewRevision]:
        with self.connect() as con:
            return [self._rev(r) for r in con.execute(
                "SELECT * FROM reviews WHERE document_id=? ORDER BY revision", (doc_id,))]

    def latest_review(self, doc_id: str, action: str | None = None) -> ReviewRevision | None:
        sql = "SELECT * FROM reviews WHERE document_id=?"
        args: list = [doc_id]
        if action:
            sql += " AND action=?"
            args.append(action)
        with self.connect() as con:
            r = con.execute(sql + " ORDER BY revision DESC LIMIT 1", args).fetchone()
            return self._rev(r) if r else None

    # ------------------------------------------------------------------ approved records
    def approved_records(self) -> list[ApprovedRecord]:
        out = []
        for doc in self.list_documents([DocumentStatus.APPROVED]):
            rev = self.latest_review(doc.id, "approve")
            if rev is None:  # defensive: approved status without an approval revision is not exported
                continue
            ext = self.latest_extraction(doc.id) or {}
            ai = json.loads(ext["normalized_json"]) if ext.get("normalized_json") else {}
            approved = rev.values.to_json_dict()
            corrected = [f for f in approved if approved[f] != ai.get(f)]
            out.append(ApprovedRecord(
                document_id=doc.id, filename=doc.original_filename, values=rev.values, revision=rev.revision,
                reviewer=rev.reviewer, approved_at=rev.created_at, corrected_fields=corrected,
                extraction_provider=ext.get("provider"), extraction_model=ext.get("model"),
                prompt_version=ext.get("prompt_version"),
            ))
        return sorted(out, key=lambda a: a.approved_at)

    def find_approved_duplicates(self, vendor: str, invoice_number: str, exclude_doc_id: str | None = None) -> list[str]:
        key = (norm_key(vendor), norm_key(invoice_number).replace(" ", ""))
        hits = []
        for rec in self.approved_records():
            if rec.document_id == exclude_doc_id:
                continue
            if (norm_key(rec.values.vendor), norm_key(rec.values.invoice_number).replace(" ", "")) == key:
                hits.append(rec.document_id)
        return hits
