"""AI Invoice Processor - Streamlit UI.

Run:  streamlit run app.py
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import uuid
from dataclasses import replace
from pathlib import Path

import streamlit as st

from src.config import PROJECT_ROOT, load_settings
from src.providers.rules_provider import RulesProvider
from src.export import export_csv
from src.ingest import UploadError, check_upload, render_preview
from src.models import FIELD_NAMES, DocumentStatus, InvalidTransition
from src.pipeline import ingest_bytes, process_document, retry_document
from src.review import ReviewError, approve, load_state, reject, reopen, save_correction
from src.storage import Store
from src.validate import blocking, needs_ack

st.set_page_config(page_title="Invoice Processor", page_icon="🧾", layout="wide")

# Streamlit Community Cloud stores settings as "secrets"; expose top-level string values as
# environment variables so src.config reads them the same way it reads a local .env file.
try:
    for _k, _v in st.secrets.items():
        if isinstance(_v, (str, int, float, bool)) and _k not in os.environ:
            os.environ[_k] = str(_v)
except Exception:  # no secrets file locally - that's fine
    pass

LABELS = {
    "vendor": "Vendor", "invoice_number": "Invoice number", "invoice_date": "Invoice date (YYYY-MM-DD)",
    "currency": "Currency (ISO code, e.g. USD)", "subtotal": "Subtotal", "tax": "Tax", "total": "Total",
}
STATUS_BADGE = {
    "uploaded": "⚪ uploaded", "text_ready": "⚪ text ready", "extracted": "🔵 extracted",
    "review_required": "🟡 review required", "approved": "🟢 approved", "rejected": "⚫ rejected",
    "failed": "🔴 failed",
}
PAGES = ["Upload", "Review", "Records & export", "Evaluation"]


@st.cache_resource
def get_store(db_path: str) -> Store:
    return Store(db_path)


SAMPLES_DIR = PROJECT_ROOT / "data" / "samples"
DEMO_ROOT = Path(tempfile.gettempdir()) / "invoice-demo-sessions"
SAMPLE_LABELS = {
    "inv_001.pdf": "Clean digital PDF (INR, GST)",
    "inv_008.jpg": "Phone-photo style scan (rotated, blurry JPEG)",
    "inv_009.pdf": "Scanned PDF with no text layer (needs OCR)",
    "inv_004.pdf": "Total doesn't add up (arithmetic mismatch)",
    "inv_006.pdf": "Discount + shipping (unresolved total)",
    "inv_005.pdf": "Missing invoice number",
    "inv_002.pdf": "European number format (1.234,56)",
    "inv_003.pdf": "Two-page invoice",
    "inv_010.pdf": "Bare $ only - currency not stated",
    "inv_011.png": "Scan: missing date + inconsistent total",
    "inv_012.pdf": "Formula-like text (CSV escaping test)",
    "inv_007.png": "Scanned PNG (SGD)",
    "bad/truncated_invoice.pdf": "Broken PDF (should be rejected)",
    "bad/not_really_a.png": "Text file renamed to .png (should be rejected)",
}

base_settings = load_settings()
ss = st.session_state
ss.setdefault("page", "Upload")
ss.setdefault("doc_id", None)
ss.setdefault("flash", None)
ss.setdefault("llm_calls", 0)


def cleanup_old_demo_sessions(max_age_s: int = 3 * 3600) -> None:
    if not DEMO_ROOT.exists():
        return
    now = time.time()
    for d in DEMO_ROOT.iterdir():
        try:
            if d.is_dir() and now - d.stat().st_mtime > max_age_s:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


if base_settings.demo_mode:
    # Every visitor gets a private sandbox that disappears after a few hours.
    if "sandbox" not in ss:
        cleanup_old_demo_sessions()
        ss.sandbox = str(DEMO_ROOT / uuid.uuid4().hex)
    settings = replace(base_settings, data_dir=Path(ss.sandbox))
else:
    settings = base_settings
store = get_store(str(settings.db_path))


def provider_for_this_run():
    """None = use the configured provider. In demo mode, fall back to the offline extractor
    once this session has used its LLM allowance, so a public demo can't run up API costs."""
    if settings.demo_mode and settings.llm_provider != "rules":
        if ss.llm_calls >= settings.demo_max_llm_calls:
            return RulesProvider()
        ss.llm_calls += 1
    return None


def go(page: str, doc_id: str | None = None) -> None:
    ss.page = page
    if doc_id:
        ss.doc_id = doc_id


def flash(kind: str, msg: str) -> None:
    ss.flash = (kind, msg)


# ----------------------------------------------------------------------------- sidebar
with st.sidebar:
    st.title("🧾 Invoice Processor")
    st.radio("Go to", PAGES, key="page")
    if settings.demo_mode:
        st.info("**Public demo.** Your uploads and records live in a private sandbox for this browser "
                "session and are deleted after a few hours. Please use the sample invoices, "
                "not real ones.")
        if st.button("Start over (clear my sandbox)"):
            shutil.rmtree(ss.sandbox, ignore_errors=True)
            for k in list(ss.keys()):
                del ss[k]
            st.rerun()
    st.divider()
    st.caption("**Extractor**")
    if settings.llm_provider == "rules" and settings.demo_mode:
        st.caption("`rules` - this demo runs the free offline extractor (no LLM API calls). The same "
                   "pipeline supports Claude or OpenAI structured extraction; see the GitHub README.")
    elif settings.llm_provider == "rules":
        st.caption("`rules` - offline regex baseline (no AI, no data leaves this computer). "
                   "Set `LLM_PROVIDER` in `.env` to use an LLM.")
    else:
        st.caption(f"🟢 **Live LLM:** `{settings.llm_provider}` / `{settings.llm_model or 'LLM_MODEL not set'}` "
                   "with structured JSON output")
        st.caption("⚠️ Invoice **text** is sent to this provider's API for extraction. "
                   "Files and the database stay local.")
        if settings.demo_mode:
            left = max(0, settings.demo_max_llm_calls - ss.llm_calls)
            st.caption(f"LLM extractions left this session: {left} (then the offline extractor is used).")
    st.caption(f"Limits: {settings.max_upload_mb} MB, {settings.max_pdf_pages} PDF pages. PDF, PNG, JPEG.")
    counts = {s.value: 0 for s in DocumentStatus}
    for d in store.list_documents():
        counts[d.status.value] += 1
    st.caption(" · ".join(f"{STATUS_BADGE[k]}: {v}" for k, v in counts.items() if v) or "No documents yet")

if ss.flash:
    kind, msg = ss.flash
    getattr(st, kind)(msg)
    ss.flash = None


def show_preview(doc, page_no: int = 1, width: int | None = None) -> None:
    try:
        st.image(render_preview(doc.stored_path, doc.mime_type, page_no), width="stretch")
    except Exception as exc:
        st.error(f"Preview unavailable: {exc}")


# ----------------------------------------------------------------------------- upload page
def show_file(data: bytes, filename: str, key_prefix: str) -> None:
    st.write(f"**{filename}** · {len(data) / 1024:.1f} KB")
    try:
        checked = check_upload(data, filename, settings)
    except UploadError as exc:
        st.error(f"This file can't be processed: {exc}")
        st.info("Nothing was saved. Fix the file and upload it again.")
        return

    existing = store.find_by_hash(checked.sha256)
    left, right = st.columns([1, 1])
    with left:
        if checked.mime_type == "application/pdf":
            st.caption(f"PDF · {checked.page_count} page(s) · first page preview")
            import pymupdf

            with pymupdf.open(stream=data, filetype="pdf") as d:
                st.image(d.load_page(0).get_pixmap(dpi=90).tobytes("png"), width="stretch")
        else:
            st.image(data, width="stretch")
    with right:
        if existing:
            st.warning(f"This exact file was already uploaded as **{existing.original_filename}** "
                       f"(status: {STATUS_BADGE[existing.status.value]}). It won't be stored twice.")
            st.button("Open existing document", on_click=go, args=("Review", existing.id), key=f"open_{key_prefix}_{filename}")
            return
        if st.button("Process invoice", type="primary", key=f"proc_{key_prefix}_{filename}"):
            with st.status("Processing…", expanded=True) as status:
                st.write("Saving file under a generated ID…")
                res = ingest_bytes(store, settings, data, filename)
                st.write("Reading text (embedded PDF text, OCR where needed) and extracting fields…")
                t0 = time.perf_counter()
                provider = provider_for_this_run()
                final = process_document(store, settings, res.document.id, provider=provider)
                if (final == DocumentStatus.FAILED and settings.demo_mode and provider is None
                        and settings.llm_provider != "rules"):
                    # Keep the public demo usable if the LLM is rate-limited or down. The failed
                    # attempt stays in the extraction history.
                    failed_msg = (store.latest_extraction(res.document.id) or {}).get("error") or ""
                    st.write(f"LLM call failed ({failed_msg[:120]}); using the offline extractor instead…")
                    final = retry_document(store, settings, res.document.id, provider=RulesProvider())
                status.update(label=f"Done in {time.perf_counter() - t0:.1f}s: {STATUS_BADGE[final.value]}",
                              state="complete")
            ss.doc_id = res.document.id
            if final == DocumentStatus.FAILED:
                st.error("Extraction failed. Open the document to retry or enter the values manually.")
            else:
                st.success("Extracted. A person must review and approve it.")
            st.button("Review this invoice →", type="primary", on_click=go, args=("Review", res.document.id),
                      key=f"rev_{key_prefix}_{filename}")


def page_upload() -> None:
    st.header("Upload an invoice")
    st.write("Upload one invoice as **PDF, PNG or JPEG**. The app reads its text (OCR for scans), "
             "extracts fields, runs checks, and sends it to review. Nothing is approved automatically.")
    tab_sample, tab_upload = st.tabs(["Try a sample invoice", "Upload your own file"])
    with tab_sample:
        st.caption("Synthetic invoices that exercise each part of the pipeline.")
        choice = st.selectbox("Sample", list(SAMPLE_LABELS), format_func=lambda k: f"{SAMPLE_LABELS[k]}  ·  {k}")
        path = SAMPLES_DIR / choice
        if path.exists():
            show_file(path.read_bytes(), Path(choice).name, "sample")
    with tab_upload:
        if settings.demo_mode:
            st.warning("This is a public demo: please don't upload real or confidential invoices.")
        up = st.file_uploader("Invoice file", type=["pdf", "png", "jpg", "jpeg"], accept_multiple_files=False)
        if up is not None:
            show_file(up.getvalue(), up.name, "upload")


# ----------------------------------------------------------------------------- review page
def field_input_key(doc_id: str, state, name: str) -> str:
    version = state.latest_review.id if state.latest_review else f"e{(state.extraction or {}).get('id')}"
    return f"f_{doc_id}_{version}_{name}"


def page_review() -> None:
    docs = store.list_documents()
    if not docs:
        st.info("No documents yet. Upload one first.")
        return
    order = {"review_required": 0, "failed": 1, "approved": 2, "rejected": 3}
    docs.sort(key=lambda d: (order.get(d.status.value, 4), d.created_at), reverse=False)
    ids = [d.id for d in docs]
    if ss.doc_id not in ids:
        ss.doc_id = ids[0]
    label = {d.id: f"{STATUS_BADGE[d.status.value]} · {d.original_filename} · {d.created_at:%Y-%m-%d %H:%M} · {d.id[:8]}"
             for d in docs}
    doc_id = st.selectbox("Document", ids, index=ids.index(ss.doc_id), format_func=label.get)
    ss.doc_id = doc_id
    state = load_state(store, doc_id)
    doc = state.document

    st.subheader(f"{doc.original_filename}  ·  {STATUS_BADGE[doc.status.value]}")
    left, right = st.columns([1.1, 1], gap="large")

    # ---- left: original document + raw text
    with left:
        page_no = 1
        if doc.page_count > 1:
            page_no = st.radio("Page", list(range(1, doc.page_count + 1)), horizontal=True, key=f"pg_{doc_id}")
        show_preview(doc, page_no)
        pages = store.get_pages(doc_id)
        ocr_pages = [p.page_number for p in pages if p.method == "ocr"]
        st.caption(f"Text source: {', '.join(f'p{p.page_number}={p.method}' for p in pages) or 'not read'}"
                   + (f" · OCR used on page(s) {ocr_pages}" if ocr_pages else ""))
        with st.expander("Raw text (debug)"):
            for p in pages:
                conf = f", OCR confidence {p.ocr_confidence:.0f}" if p.ocr_confidence is not None else ""
                st.markdown(f"**Page {p.page_number}** - {p.method}, {p.char_count} usable chars{conf}"
                            + (f", rotated {p.rotation_applied}°" if p.rotation_applied else "")
                            + (f" - _{p.note}_" if p.note else ""))
                st.code(p.text or "(no text)", language=None)

    # ---- right: fields, evidence, warnings, actions
    with right:
        ext = state.extraction
        if ext:
            meta = f"Extractor: `{ext['provider']}`" + (f" / `{ext['model']}`" if ext.get("model") else "") \
                   + f" · prompt `{ext['prompt_version']}` · {ext.get('duration_ms') or 0} ms"
            if ext.get("input_tokens") is not None:
                meta += f" · tokens {ext['input_tokens']}/{ext['output_tokens']}"
            if ext.get("cost_usd"):
                meta += f" · ${ext['cost_usd']}"
            st.caption(meta)

        if doc.status == DocumentStatus.FAILED:
            st.error(f"Extraction failed: {doc.error or (ext or {}).get('error')}")
            c1, c2 = st.columns(2)
            if c1.button("Retry extraction"):
                with st.spinner("Retrying…"):
                    retry_document(store, settings, doc_id, provider=provider_for_this_run())
                st.rerun()
            c2.caption("…or enter the values below yourself and click **Save correction**.")

        errs, warns = blocking(state.warnings), needs_ack(state.warnings)
        infos = [w for w in state.warnings if w.severity == "info"]
        if errs:
            st.error("**Must be fixed before approval:**\n" + "\n".join(f"- {w.message}" for w in errs))
        if warns:
            st.warning("**Check before approving:**\n" + "\n".join(f"- {w.message}" for w in warns))
        for w in infos:
            st.info(w.message)
        if not state.warnings and doc.status in (DocumentStatus.REVIEW_REQUIRED,):
            st.success("No rule violations found. Still compare every value with the document before approving.")

        editable = doc.status in (DocumentStatus.REVIEW_REQUIRED, DocumentStatus.FAILED)
        current = state.current_values.as_strings()
        ai = state.ai_values.as_strings() if state.ai_values else {k: None for k in FIELD_NAMES}
        by_field: dict[str, list] = {}
        for w in state.warnings:
            by_field.setdefault(w.field, []).append(w)

        if editable:
            with st.form(f"review_{doc_id}"):
                form: dict[str, str | None] = {}
                for name in FIELD_NAMES:
                    marker = " ⚠️" if name in by_field else ""
                    form[name] = st.text_input(
                        LABELS[name] + marker, value=current[name] or "", key=field_input_key(doc_id, state, name),
                        placeholder="(missing - enter from document or leave empty)",
                    ) or None
                    ev = state.evidence.get(name)
                    bits = [f"AI value: `{ai[name]}`" if ai[name] is not None else "AI value: _none (null)_"]
                    if ev:
                        bits.append(f"evidence{f' p.{ev.page}' if ev.page else ''}: “{ev.text[:90]}”")
                    elif ai[name] is not None:
                        bits.append("no evidence")
                    st.caption(" · ".join(bits))
                    for w in by_field.get(name, []):
                        st.caption(f"{'❌' if w.severity == 'error' else '⚠️' if w.severity == 'warning' else 'ℹ️'} {w.message}")
                st.divider()
                reason = st.text_input("Note / reason (required to reject)", key=f"reason_{doc_id}")
                inspected = st.checkbox("I compared every value above with the original document.",
                                        key=f"insp_{doc_id}")
                ack = st.checkbox("I have checked the warnings shown for this invoice.", key=f"ack_{doc_id}")
                c1, c2, c3 = st.columns(3)
                do_save = c1.form_submit_button("💾 Save correction")
                do_approve = c2.form_submit_button("✅ Approve", type="primary")
                do_reject = c3.form_submit_button("⛔ Reject")
            try:
                if do_save:
                    rev, ws = save_correction(store, settings, doc_id, form, reason)
                    flash("success", f"Saved revision {rev.revision}. {len(blocking(ws))} blocking issue(s) remain.")
                    st.rerun()
                if do_approve:
                    rev = approve(store, settings, doc_id, form, inspected_original=inspected,
                                  acknowledge_warnings=ack, reason=reason)
                    flash("success", f"Approved (revision {rev.revision}). The approved values are now locked.")
                    st.rerun()
                if do_reject:
                    reject(store, settings, doc_id, reason, form)
                    flash("info", "Rejected. It will not be exported.")
                    st.rerun()
            except (ReviewError, InvalidTransition) as exc:
                st.error(str(exc))
                for w in getattr(exc, "warnings", []):
                    st.caption(f"- {LABELS.get(w.field, w.field or 'document')}: {w.message}")
        else:
            snap = state.current_values.as_strings()
            st.markdown("**Approved values (locked)**" if doc.status == DocumentStatus.APPROVED else "**Values at rejection**")
            st.table({"Field": [LABELS[k].split(" (")[0] for k in FIELD_NAMES],
                      "Value": [snap[k] if snap[k] is not None else "—" for k in FIELD_NAMES],
                      "Original AI value": [ai[k] if ai[k] is not None else "—" for k in FIELD_NAMES]})
            with st.form(f"reopen_{doc_id}"):
                why = st.text_input("Reason for reopening")
                if st.form_submit_button("↩️ Reopen for review"):
                    try:
                        reopen(store, settings, doc_id, why)
                        flash("info", "Reopened. The earlier approval stays in the history.")
                        st.rerun()
                    except (ReviewError, InvalidTransition) as exc:
                        st.error(str(exc))

    # ---- history (full width)
    with st.expander(f"History ({len(state.history)} revision(s)) and original AI extraction"):
        if state.history:
            st.dataframe([{
                "rev": r.revision, "action": r.action, "at (UTC)": r.created_at.strftime("%Y-%m-%d %H:%M:%S"),
                "reviewer": r.reviewer, "reason": r.reason or "",
                "changed vs AI": "; ".join(f"{k}: {v.original} → {v.corrected}" for k, v in r.changes.items()),
                "acknowledged": ", ".join(r.acknowledged_warnings),
            } for r in state.history], hide_index=True, width="stretch")
        else:
            st.caption("No reviewer actions yet.")
        for e in store.list_extractions(doc_id):
            st.markdown(f"**Extraction #{e['id']}** · {e['created_at']} · `{e['provider']}` · ok={bool(e['ok'])}"
                        + (f" · {e['error_kind']}: {e['error']}" if e.get("error") else ""))
            if e.get("raw_json"):
                st.json(json.loads(e["raw_json"]), expanded=False)


# ----------------------------------------------------------------------------- records page
def page_records() -> None:
    st.header("Approved records")
    recs = store.approved_records()
    if recs:
        st.dataframe([{**r.values.as_strings(), "file": r.filename, "approved_at": r.approved_at.isoformat(),
                       "revision": r.revision, "corrected": ", ".join(r.corrected_fields)} for r in recs],
                     hide_index=True, width="stretch")
        st.download_button("⬇️ Download approved invoices (CSV)", export_csv(recs),
                           file_name="approved_invoices.csv", mime="text/csv", type="primary")
        st.caption("Only approved records are exported. Free-text cells that begin with = + - @ are prefixed "
                   "with ' so spreadsheet software treats them as text.")
    else:
        st.info("No approved invoices yet.")
    st.subheader("All documents")
    docs = store.list_documents()
    for d in docs:
        c1, c2 = st.columns([5, 1])
        c1.write(f"{STATUS_BADGE[d.status.value]} · **{d.original_filename}** · {d.created_at:%Y-%m-%d %H:%M} · `{d.id[:8]}`")
        c2.button("Open", key=f"open_{d.id}", on_click=go, args=("Review", d.id))


# ----------------------------------------------------------------------------- evaluation page
def page_evaluation() -> None:
    st.header("Evaluation on sample invoices")
    st.write("Extraction output (before human correction) compared with the human answer key "
             "`data/ground_truth.csv`. Run from a terminal with `python -m src.evaluate`, or here:")
    c1, c2 = st.columns(2)
    split = c1.selectbox("Samples", ["holdout", "all", "dev"])
    # In the public demo only the free offline extractor can be evaluated (12 LLM calls per run).
    options = ["rules"] if settings.demo_mode else sorted({settings.llm_provider, "rules"})
    prov = c2.selectbox("Extractor", options)
    out_dir = settings.data_dir / "reports" if settings.demo_mode else PROJECT_ROOT / "reports"
    if st.button("Run evaluation"):
        from src.evaluate import run

        with st.spinner("Processing sample invoices (OCR takes a few seconds per scan)…"):
            try:
                run(prov, split, out_dir=out_dir)
            except Exception as exc:
                st.error(f"Evaluation failed: {exc}")
    reports = sorted(out_dir.glob("eval_*.md")) if out_dir.exists() else []
    committed = sorted((PROJECT_ROOT / "reports").glob("eval_*.md"))
    if settings.demo_mode and committed:
        reports += [p for p in committed if p not in reports]
    if not reports:
        st.info("No evaluation reports yet.")
    for i, p in enumerate(reports):
        with st.expander(p.name, expanded=i == 0):
            st.markdown(p.read_text(encoding="utf-8"))


{"Upload": page_upload, "Review": page_review, "Records & export": page_records,
 "Evaluation": page_evaluation}[ss.page]()
