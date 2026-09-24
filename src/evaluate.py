"""Evaluate extraction against the human answer key (data/ground_truth.csv).

Compares the extractor's values BEFORE any human correction with the answer key.

    python -m src.evaluate                      # provider from LLM_PROVIDER, all samples
    python -m src.evaluate --provider rules --split holdout

Writes reports/eval_<provider>_<split>.md and .json. Uses a throwaway database, so the
app's own data is untouched. Every percentage is reported with its sample size.
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import tempfile
import time
from collections import Counter
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from .config import PROJECT_ROOT, load_settings
from .extract import get_provider
from .models import AMOUNT_FIELDS, FIELD_NAMES
from .normalize import ParseError, normalize_currency, normalize_text, parse_amount, parse_date
from .pipeline import ingest_bytes, process_document
from .review import load_state
from .storage import Store

GT_PATH = PROJECT_ROOT / "data" / "ground_truth.csv"
SAMPLES_DIR = PROJECT_ROOT / "data" / "samples"


def _norm(field: str, value: str | None):
    if value is None or str(value).strip() == "":
        return None
    try:
        if field in AMOUNT_FIELDS:
            return parse_amount(value)
        if field == "invoice_date":
            return parse_date(value)
    except ParseError:
        return ("unparseable", value)
    if field == "currency":
        return normalize_currency(value)
    return normalize_text(value).casefold()


def classify(field: str, expected, got) -> str:
    if expected == got:
        return "correct"
    if got is None:
        return "missing_value"
    if expected is None:
        return "invented_value"  # extractor returned a value the document does not contain
    return "wrong_value"


def pct(k: int, n: int) -> str:
    return f"{(100 * k / n):.1f}% ({k}/{n})" if n else "n/a (n=0)"


def run(provider_name: str | None = None, split: str = "all", out_dir: Path | None = None) -> dict:
    settings = load_settings(**({"llm_provider": provider_name} if provider_name else {}))
    provider = get_provider(settings)
    with GT_PATH.open(newline="", encoding="utf-8") as f:
        gt_rows = [r for r in csv.DictReader(f) if split == "all" or r["split"] == split]

    per_doc = []
    with tempfile.TemporaryDirectory() as tmp:
        s = replace(settings, data_dir=Path(tmp))
        store = Store(s.db_path)
        for row in gt_rows:
            path = SAMPLES_DIR / row["filename"]
            t0 = time.perf_counter()
            res = ingest_bytes(store, s, path.read_bytes(), row["filename"])
            status = process_document(store, s, res.document.id, provider=provider)
            elapsed = time.perf_counter() - t0
            state = load_state(store, res.document.id)
            ext = state.extraction or {}
            pages = store.get_pages(res.document.id)
            got_strings = state.ai_values.as_strings() if state.ai_values else {k: None for k in FIELD_NAMES}
            fields = {}
            for name in FIELD_NAMES:
                exp, got = _norm(name, row[name]), _norm(name, got_strings[name])
                fields[name] = {"expected": row[name] or None, "got": got_strings[name],
                                "result": classify(name, exp, got)}
            per_doc.append({
                "sample_id": row["sample_id"], "filename": row["filename"], "split": row["split"],
                "status": status.value, "ocr_pages": [p.page_number for p in pages if p.method == "ocr"],
                "seconds": round(elapsed, 3), "extraction_ms": ext.get("duration_ms"),
                "prompt_version": ext.get("prompt_version"),
                "input_tokens": ext.get("input_tokens"), "output_tokens": ext.get("output_tokens"),
                "cost_usd": ext.get("cost_usd"), "extraction_error": ext.get("error"),
                "warnings": [f"{w.severity}:{w.code}" + (f"({w.field})" if w.field else "") for w in state.warnings],
                "fields": fields,
            })

    n = len(per_doc)
    field_acc = {f: sum(d["fields"][f]["result"] == "correct" for d in per_doc) for f in FIELD_NAMES}
    all_correct = sum(all(d["fields"][f]["result"] == "correct" for f in FIELD_NAMES) for d in per_doc)
    flagged = sum(bool(d["warnings"]) for d in per_doc)
    blocked = sum(any(w.startswith("error:") for w in d["warnings"]) for d in per_doc)
    failed = sum(d["status"] == "failed" for d in per_doc)
    errors = Counter(d["fields"][f]["result"] for d in per_doc for f in FIELD_NAMES
                     if d["fields"][f]["result"] != "correct")
    costs = [Decimal(d["cost_usd"]) for d in per_doc if d["cost_usd"] is not None]
    secs = [d["seconds"] for d in per_doc]
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "provider": provider.name, "model": getattr(provider, "model", None),
        "prompt_version": next((d["prompt_version"] for d in per_doc if d["prompt_version"]), None),
        "split": split, "n_documents": n, "n_fields": n * len(FIELD_NAMES),
        "field_accuracy": {f: {"correct": field_acc[f], "n": n} for f in FIELD_NAMES},
        "overall_field_accuracy": {"correct": sum(field_acc.values()), "n": n * len(FIELD_NAMES)},
        "document_all_fields_correct": {"correct": all_correct, "n": n},
        "manual_review_required": {"count": n, "n": n, "note": "every document requires review by policy"},
        "flagged_with_warnings": {"count": flagged, "n": n},
        "approval_blocked_until_corrected": {"count": blocked, "n": n},
        "extraction_failed": {"count": failed, "n": n},
        "error_types": dict(errors),
        "seconds_per_document": {"mean": round(statistics.mean(secs), 3) if secs else None,
                                 "median": round(statistics.median(secs), 3) if secs else None,
                                 "max": round(max(secs), 3) if secs else None},
        "api_cost_usd": ({"total": str(sum(costs)), "per_document": str(sum(costs) / len(costs)), "n_with_cost": len(costs)}
                         if costs else "not available (provider reported no token usage or prices not configured)"),
        "documents": per_doc,
    }
    out_dir = out_dir or (PROJECT_ROOT / "reports")
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"eval_{provider.name}_{split}"
    (out_dir / f"{stem}.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    (out_dir / f"{stem}.md").write_text(to_markdown(summary), encoding="utf-8")
    return summary


def to_markdown(s: dict) -> str:
    n = s["n_documents"]
    lines = [
        f"### Extraction evaluation - provider `{s['provider']}` ({s['model']}), prompt `{s['prompt_version']}`, "
        f"split `{s['split']}`",
        "",
        f"Generated {s['generated_at']}. **Sample size: n = {n} documents, {s['n_fields']} fields.** "
        "Values are compared BEFORE human correction against `data/ground_truth.csv`.",
        "",
        "| Metric | Result |",
        "|---|---|",
        f"| Overall field accuracy | {pct(s['overall_field_accuracy']['correct'], s['overall_field_accuracy']['n'])} |",
        f"| Documents with all 7 fields correct | {pct(s['document_all_fields_correct']['correct'], n)} |",
        f"| Manual review required (policy) | {pct(n, n)} |",
        f"| Documents flagged with >=1 warning | {pct(s['flagged_with_warnings']['count'], n)} |",
        f"| Documents blocked from approval until corrected | {pct(s['approval_blocked_until_corrected']['count'], n)} |",
        f"| Extraction failures | {pct(s['extraction_failed']['count'], n)} |",
        f"| Processing time per document (mean / median / max) | {s['seconds_per_document']['mean']}s / "
        f"{s['seconds_per_document']['median']}s / {s['seconds_per_document']['max']}s |",
        f"| API cost | {s['api_cost_usd'] if isinstance(s['api_cost_usd'], str) else s['api_cost_usd']['total'] + ' USD total (' + s['api_cost_usd']['per_document'] + ' per doc)'} |",
        "",
        "#### Accuracy by field",
        "",
        "| Field | Exact match |",
        "|---|---|",
    ]
    for f, v in s["field_accuracy"].items():
        lines.append(f"| {f} | {pct(v['correct'], v['n'])} |")
    lines += ["", "#### Error types (field level)", ""]
    if s["error_types"]:
        lines += [f"- {k}: {v}" for k, v in sorted(s["error_types"].items(), key=lambda kv: -kv[1])]
    else:
        lines.append("- none")
    lines += ["", "#### Per document", "", "| Sample | OCR pages | Status | Wrong/missing fields | Warnings | Seconds |",
              "|---|---|---|---|---|---|"]
    for d in s["documents"]:
        bad = [f"{f} (expected {v['expected']!r}, got {v['got']!r})" for f, v in d["fields"].items() if v["result"] != "correct"]
        lines.append(f"| {d['sample_id']} ({d['split']}) | {d['ocr_pages'] or '-'} | {d['status']} | "
                     f"{'; '.join(bad) or 'all correct'} | {', '.join(d['warnings']) or '-'} | {d['seconds']} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", choices=["anthropic", "openai", "gemini", "rules"], help="default: LLM_PROVIDER")
    ap.add_argument("--split", choices=["all", "dev", "holdout"], default="all")
    args = ap.parse_args()
    s = run(args.provider, args.split)
    print(to_markdown({k: v for k, v in s.items()}))


if __name__ == "__main__":
    main()
