"""Headless end-to-end demo (no browser needed). Uses a throwaway database.

    python scripts/demo.py

1. Process a clean digital PDF -> review -> approve.
2. Process a scanned invoice with a missing value -> see warning -> correct -> approve.
3. Process an invoice whose printed total is inconsistent -> approval blocked -> reject.
4. Reopen the first record, show the history, re-approve.
5. Export approved records to CSV.
"""
from __future__ import annotations

import sys
import tempfile
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import load_settings  # noqa: E402
from src.export import export_csv  # noqa: E402
from src.pipeline import ingest_bytes, process_document  # noqa: E402
from src.review import ReviewError, approve, load_state, reject, reopen  # noqa: E402
from src.storage import Store  # noqa: E402

SAMPLES = ROOT / "data" / "samples"


def show(store, doc_id, title):
    st = load_state(store, doc_id)
    pages = store.get_pages(doc_id)
    print(f"\n== {title}: {st.document.original_filename} -> {st.document.status.value}")
    print("   text:", ", ".join(f"p{p.page_number}={p.method}" for p in pages))
    for k, v in st.current_values.as_strings().items():
        ev = st.evidence.get(k)
        print(f"   {k:15} {str(v):32} {('<- ' + repr(ev.text[:50])) if ev else ''}")
    for w in st.warnings:
        print(f"   [{w.severity}] {w.code}: {w.message}")
    return st


def main():
    with tempfile.TemporaryDirectory() as tmp:
        settings = replace(load_settings(), data_dir=Path(tmp))
        store = Store(settings.db_path)
        print(f"Extractor: {settings.llm_provider}")

        def run(name):
            res = ingest_bytes(store, settings, (SAMPLES / name).read_bytes(), name)
            process_document(store, settings, res.document.id)
            return res.document.id

        a = run("inv_001.pdf")
        st = show(store, a, "1. Clean digital PDF")
        approve(store, settings, a, st.current_values.as_strings(), inspected_original=True, acknowledge_warnings=True)
        print("   -> approved")

        b = run("inv_010.pdf")
        st = show(store, b, "2. Invoice with missing values")
        form = st.current_values.as_strings()
        try:
            approve(store, settings, b, form, inspected_original=True, acknowledge_warnings=True)
        except ReviewError as e:
            print(f"   approval blocked: {e} ({', '.join(w.code + ':' + str(w.field) for w in e.warnings)})")
        form.update(vendor=form["vendor"] or "Maple Ridge Consulting", currency=form["currency"] or "USD")
        approve(store, settings, b, form, inspected_original=True, acknowledge_warnings=True,
                reason="Vendor from letterhead; USD confirmed from US address")
        print("   -> corrected and approved")

        c = run("inv_011.png")
        st = show(store, c, "3. Scan with inconsistent total")
        try:
            approve(store, settings, c, st.current_values.as_strings(), inspected_original=True, acknowledge_warnings=True)
        except ReviewError as e:
            print(f"   approval blocked: {', '.join(w.code for w in e.warnings)}")
        reject(store, settings, c, "Printed total does not match subtotal + tax; returned to vendor")
        print("   -> rejected")

        reopen(store, settings, a, "Demo: reopen to show history")
        st = load_state(store, a)
        approve(store, settings, a, st.current_values.as_strings(), inspected_original=True, acknowledge_warnings=True)
        print("\n== 4. History of", st.document.original_filename)
        for r in store.list_reviews(a):
            print(f"   rev {r.revision}: {r.action:8} {r.created_at:%H:%M:%S} {r.reason or ''}")

        print("\n== 5. CSV export (approved only)\n")
        print(export_csv(store.approved_records()))


if __name__ == "__main__":
    main()
