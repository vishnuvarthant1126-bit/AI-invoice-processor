#!/usr/bin/env python3
"""Invoice header extraction with mandatory human approval - agent-skill CLI.

The agent running this skill does the extraction itself (no API key needed). This script
does everything that must NOT be left to a model:

  read    check the file, get text per page (embedded PDF text, or Tesseract OCR)
  check   parse the agent's extraction and run deterministic rules (arithmetic, dates,
          currency, duplicates, evidence quotes); apply reviewer corrections with --set
  export  append an APPROVED record to a CSV ledger - refuses while any error remains,
          and refuses warnings unless --ack-warnings is passed

Every command prints JSON to stdout. Exit code 0 = ok, 1 = blocked / bad input, 2 = usage.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from invoicekit.config import load_settings  # noqa: E402
from invoicekit.ingest import UploadError, check_upload  # noqa: E402
from invoicekit.models import FIELD_NAMES, Evidence, RawExtraction, ValidationWarning  # noqa: E402
from invoicekit.normalize import parse_values  # noqa: E402
from invoicekit.ocr import document_text_for_llm, read_document_text  # noqa: E402
from invoicekit.validate import validate_values  # noqa: E402

PROMPT_VERSION = "extraction-v1"
CSV_COLUMNS = [
    "file", "sha256", "vendor", "invoice_number", "invoice_date", "currency",
    "subtotal", "tax", "total", "approved_by", "approved_at", "corrected_fields",
    "acknowledged_warnings", "prompt_version",
]
FREE_TEXT = {"file", "vendor", "invoice_number", "currency", "approved_by", "corrected_fields",
             "acknowledged_warnings"}
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")


def out(obj: dict, code: int = 0) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))
    sys.exit(code)


def fail(msg: str, code: int = 1, **extra) -> None:
    out({"ok": False, "error": msg, **extra}, code)


def escape_cell(value: str) -> str:
    if value and (value.startswith(FORMULA_PREFIXES) or value.lstrip().startswith(FORMULA_PREFIXES[:4])):
        return "'" + value
    return value


def _unescape(value: str) -> str:
    return value[1:] if value.startswith("'") else value


def _norm(s: str | None) -> str:
    return re.sub(r"\s+", " ", s or "").strip().casefold()


def load_json(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        fail(f"File not found: {path}")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        fail(f"{path} is not valid JSON: {exc}")


def ledger_rows(csv_path: str | None) -> list[dict]:
    if not csv_path or not Path(csv_path).exists():
        return []
    with open(csv_path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def duplicate_lookup(rows: list[dict]):
    def lookup(vendor: str, number: str) -> list[str]:
        return [r.get("sha256", "")[:12] or "row" for r in rows
                if _norm(_unescape(r.get("vendor", ""))) == _norm(vendor)
                and _norm(_unescape(r.get("invoice_number", ""))) == _norm(number)]
    return lookup


def summarize(warnings: list[ValidationWarning]) -> dict:
    return {
        "errors": [w.model_dump() for w in warnings if w.severity == "error"],
        "warnings": [w.model_dump() for w in warnings if w.severity == "warning"],
        "info": [w.model_dump() for w in warnings if w.severity == "info"],
    }


# --------------------------------------------------------------------------- read
def cmd_read(args) -> None:
    settings = load_settings()
    path = Path(args.file)
    if not path.is_file():
        fail(f"File not found: {args.file}")
    data = path.read_bytes()
    try:
        checked = check_upload(data, path.name, settings)
    except UploadError as exc:
        fail(str(exc))

    pages = read_document_text(path, checked.mime_type, settings)
    text, truncated = document_text_for_llm(pages, settings.max_llm_text_chars)
    total_chars = sum(p.char_count for p in pages)
    notes = [f"Page {p.page_number}: {p.note}" for p in pages if p.note]
    insufficient = total_chars < settings.min_document_text_chars

    work = {
        "file": str(path.resolve()),
        "filename": path.name,
        "sha256": checked.sha256,
        "mime_type": checked.mime_type,
        "page_count": checked.page_count,
        "pages": [p.model_dump() for p in pages],
        "text_notes": notes,
        "truncated": truncated,
        "insufficient_text": insufficient,
    }
    pages_out = Path(args.out) if args.out else path.with_suffix(path.suffix + ".pages.json")
    pages_out.parent.mkdir(parents=True, exist_ok=True)
    pages_out.write_text(json.dumps(work, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    dup = [r for r in ledger_rows(args.csv) if r.get("sha256") == checked.sha256]
    out({
        "ok": True,
        "pages_file": str(pages_out),
        "page_methods": {p.page_number: p.method for p in pages},
        "text_notes": notes,
        "insufficient_text": insufficient,
        "already_in_ledger": bool(dup),
        "next": ("Too little readable text - do NOT guess. Ask the user to type the values, then run "
                 "`check` with --set for each field." if insufficient else
                 "Extract the 7 fields from document_text per references/extraction_rules.md, write the "
                 "JSON to a file, then run `check`."),
        "document_text": text,
    })


# --------------------------------------------------------------------------- check
def cmd_check(args) -> None:
    settings = load_settings()
    work = load_json(args.pages)
    page_texts = {int(p["page_number"]): p["text"] for p in work["pages"]}

    review_path = Path(args.review) if args.review else Path(args.pages.replace(".pages.json", "") + ".review.json")
    prior = load_json(str(review_path)) if review_path.exists() and not args.extraction else None

    if args.extraction:
        raw_obj = load_json(args.extraction)
        try:
            raw = RawExtraction.model_validate(raw_obj)
        except Exception as exc:
            fail("Extraction JSON does not match the schema (exactly the 7 fields, each "
                 "{value, evidence, page}, no extra keys).", details=str(exc)[:1500])
        ai_strings = {n: getattr(raw, n).value for n in FIELD_NAMES}
        evidence = {k: v.model_dump() for k, v in raw.evidence_map().items()}
        corrected: dict[str, str | None] = {}
    elif prior:
        ai_strings = prior["ai_values"]
        evidence = prior["evidence"]
        corrected = prior.get("corrections", {})
    else:
        if not args.set:
            fail("Pass --extraction <file> (first run) or --set field=value (manual entry / corrections).")
        ai_strings = {n: None for n in FIELD_NAMES}
        evidence = {}
        corrected = {}

    for item in args.set or []:
        if "=" not in item:
            fail(f"--set expects field=value, got {item!r}", 2)
        name, value = item.split("=", 1)
        name = name.strip()
        if name not in FIELD_NAMES:
            fail(f"Unknown field {name!r}. Fields: {', '.join(FIELD_NAMES)}", 2)
        corrected[name] = value.strip() or None

    strings = {n: corrected.get(n, ai_strings.get(n)) for n in FIELD_NAMES}
    values, parse_warnings = parse_values(strings)
    ai_fields = [n for n in FIELD_NAMES if n not in corrected]  # evidence only checked for AI values
    text_warnings = [ValidationWarning(code="ocr_quality", severity="warning", message=n)
                     for n in work.get("text_notes", [])]
    if work.get("insufficient_text") and not corrected:
        text_warnings.append(ValidationWarning(code="insufficient_text", severity="error",
                                               message="Little or no readable text; enter values manually."))
    if work.get("truncated"):
        text_warnings.append(ValidationWarning(code="text_truncated", severity="warning",
                                               message="Document text was truncated before extraction."))
    warnings = text_warnings + parse_warnings + validate_values(
        values, page_texts=page_texts,
        evidence={k: Evidence(**v) for k, v in evidence.items()},
        evidence_fields=ai_fields,
        duplicate_lookup=duplicate_lookup(ledger_rows(args.csv)),
        supported_currencies=settings.supported_currencies,
        tolerance=settings.amount_tolerance,
    )
    review = {
        "pages_file": str(Path(args.pages).resolve()),
        "filename": work["filename"],
        "sha256": work["sha256"],
        "ai_values": ai_strings,
        "evidence": evidence,
        "corrections": corrected,
        "values": values.as_strings(),
        **summarize(warnings),
        "checked_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }
    review_path.write_text(json.dumps(review, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    blocked = bool(review["errors"])
    out({
        "ok": True,
        "review_file": str(review_path),
        "values": review["values"],
        "evidence": evidence,
        "corrected_fields": sorted(corrected),
        "errors": review["errors"],
        "warnings": review["warnings"],
        "info": review["info"],
        "can_approve": not blocked,
        "next": ("BLOCKED: show the errors to the user. Fix with `check --set field=value` or reject."
                 if blocked else
                 "Show the values, evidence and any warnings to the user and ask for explicit approval. "
                 "Only after they approve, run `export`."),
    })


# --------------------------------------------------------------------------- export
def cmd_export(args) -> None:
    settings = load_settings()
    review = load_json(args.review)
    work = load_json(review["pages_file"])
    rows = ledger_rows(args.csv)
    if any(r.get("sha256") == review["sha256"] for r in rows):
        fail("This exact file is already in the ledger. Not exporting it twice.")

    # Re-validate now: the ledger may have changed since `check`, and the review file may have been edited.
    values, parse_warnings = parse_values(review["values"])
    corrected = review.get("corrections", {})
    ai_fields = [n for n in FIELD_NAMES if n not in corrected]
    warnings = parse_warnings + validate_values(
        values,
        page_texts={int(p["page_number"]): p["text"] for p in work["pages"]},
        evidence={k: Evidence(**v) for k, v in review.get("evidence", {}).items()},
        evidence_fields=ai_fields,
        duplicate_lookup=duplicate_lookup(rows),
        supported_currencies=settings.supported_currencies,
        tolerance=settings.amount_tolerance,
    ) + [ValidationWarning(code="ocr_quality", severity="warning", message=n) for n in work.get("text_notes", [])]
    errs = [w for w in warnings if w.severity == "error"]
    warns = [w for w in warnings if w.severity == "warning"]
    if errs:
        fail("Approval blocked: errors remain.", errors=[w.model_dump() for w in errs])
    if warns and not args.ack_warnings:
        fail("There are warnings. Show them to the user; re-run with --ack-warnings only if they "
             "confirm they checked them.", warnings=[w.model_dump() for w in warns])
    if not args.approved_by.strip():
        fail("--approved-by must name the person who approved.", 2)

    v = values.as_strings()
    row = {
        "file": review["filename"],
        "sha256": review["sha256"],
        **{k: v[k] or "" for k in FIELD_NAMES},
        "approved_by": args.approved_by.strip(),
        "approved_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "corrected_fields": ";".join(sorted(corrected)),
        "acknowledged_warnings": ";".join(sorted({w.code for w in warns})),
        "prompt_version": PROMPT_VERSION,
    }
    row = {k: escape_cell(row[k]) if k in FREE_TEXT else row[k] for k in CSV_COLUMNS}

    csv_path = Path(args.csv)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    new = not csv_path.exists() or csv_path.stat().st_size == 0
    with open(csv_path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
        if new:
            w.writeheader()
        w.writerow(row)
    out({"ok": True, "csv": str(csv_path), "row": row})


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("read", help="check a file and get its text per page")
    r.add_argument("file")
    r.add_argument("--out", help="where to write the pages JSON (default: <file>.pages.json)")
    r.add_argument("--csv", help="ledger CSV, to flag files already exported")
    r.set_defaults(func=cmd_read)

    c = sub.add_parser("check", help="validate an extraction and apply corrections")
    c.add_argument("--pages", required=True, help="pages JSON from `read`")
    c.add_argument("--extraction", help="agent's extraction JSON (first run only)")
    c.add_argument("--set", action="append", metavar="FIELD=VALUE", help="reviewer correction (repeatable)")
    c.add_argument("--review", help="review JSON path (default: next to the pages file)")
    c.add_argument("--csv", help="ledger CSV, for duplicate checks")
    c.set_defaults(func=cmd_check)

    e = sub.add_parser("export", help="append an approved record to the CSV ledger")
    e.add_argument("--review", required=True)
    e.add_argument("--csv", required=True)
    e.add_argument("--approved-by", required=True, help="name of the person who approved")
    e.add_argument("--ack-warnings", action="store_true", help="the user confirmed they checked the warnings")
    e.set_defaults(func=cmd_export)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
