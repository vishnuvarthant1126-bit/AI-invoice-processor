"""CSV export of APPROVED records only, safe to open in spreadsheet software."""
from __future__ import annotations

import csv
import io

from .models import ApprovedRecord

COLUMNS = [
    "document_id", "filename", "vendor", "invoice_number", "invoice_date", "currency",
    "subtotal", "tax", "total", "approved_at", "approved_revision", "reviewer", "corrected_fields",
    "extraction_provider", "extraction_model", "prompt_version",
]
FREE_TEXT = {"filename", "vendor", "invoice_number", "reviewer", "currency", "corrected_fields",
             "extraction_provider", "extraction_model", "prompt_version"}
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")


def escape_cell(value: str) -> str:
    """Neutralise spreadsheet formula injection (CSV injection) for free-text cells.

    A leading apostrophe makes Excel/LibreOffice/Sheets treat the cell as literal text.
    Leading whitespace is ignored by some spreadsheet apps when detecting formulas, so it is
    checked too.
    """
    if value and (value.startswith(FORMULA_PREFIXES) or value.lstrip().startswith(FORMULA_PREFIXES[:4])):
        return "'" + value
    return value


def record_row(rec: ApprovedRecord) -> dict[str, str]:
    v = rec.values.to_json_dict()
    row = {
        "document_id": rec.document_id,
        "filename": rec.filename,
        **{k: v[k] or "" for k in ("vendor", "invoice_number", "invoice_date", "currency", "subtotal", "tax", "total")},
        "approved_at": rec.approved_at.isoformat(),
        "approved_revision": str(rec.revision),
        "reviewer": rec.reviewer,
        "corrected_fields": ";".join(rec.corrected_fields),
        "extraction_provider": rec.extraction_provider or "",
        "extraction_model": rec.extraction_model or "",
        "prompt_version": rec.prompt_version or "",
    }
    return {k: escape_cell(row[k]) if k in FREE_TEXT else row[k] for k in COLUMNS}


def export_csv(records: list[ApprovedRecord]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=COLUMNS, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writeheader()
    for rec in records:
        writer.writerow(record_row(rec))
    return buf.getvalue()
