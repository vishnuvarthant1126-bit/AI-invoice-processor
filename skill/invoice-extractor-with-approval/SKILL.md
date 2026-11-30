---
name: invoice-extractor-with-approval
description: Extract the 7 header fields (vendor, invoice number, date, currency, subtotal, tax, total) from invoice PDFs, scans and photos, check them with deterministic rules, and export to a CSV ledger only after a person approves each record. Use when the user wants to read, process, log or export invoices or bills to CSV/a spreadsheet. Works offline, with no API key.
---

# Invoice Extractor with Human Approval

You (the agent) read the invoice and propose values. `scripts/invoice.py` does everything a
model must not be trusted with: file checks, OCR, arithmetic, date and currency rules,
duplicate detection, evidence checks and the CSV write. **Nothing reaches the CSV without the
user's explicit approval.**

Fields: `vendor`, `invoice_number`, `invoice_date`, `currency`, `subtotal`, `tax`, `total`.
Out of scope: line items, credit notes, payments, accounting integrations.

## Setup (once)

```bash
pip install -r <skill-dir>/requirements.txt
tesseract --version   # needed only for scans/photos
```

If Tesseract is missing, tell the user how to install it (macOS `brew install tesseract`,
Ubuntu `sudo apt-get install -y tesseract-ocr`, Windows: UB Mannheim build, then set
`TESSERACT_CMD`). Digital PDFs work without it.

Use one ledger CSV per user or project. Default to `invoices_approved.csv` in the current
directory unless the user names another path.

## Workflow (per invoice)

Accepted files: PDF (≤ 5 pages), PNG, JPEG; ≤ 10 MB.

### 1. Read the document

```bash
python <skill-dir>/scripts/invoice.py read <invoice-file> --csv <ledger.csv>
```

Returns `document_text` (with `=== Page N ===` markers), `page_methods` (embedded text or
OCR) and `text_notes` (low OCR confidence, garbled text).

- `ok: false` → tell the user the reason (corrupt, password-protected, too big…) and stop.
- `already_in_ledger: true` → tell the user this file was already exported; stop unless they
  say otherwise.
- `insufficient_text: true` → do **not** guess values. Ask the user to read them off the
  document, then go to step 3 with `--set` for each field.

### 2. Extract the fields yourself

Follow `references/extraction_rules.md` exactly. Write a JSON file next to the invoice
(e.g. `<invoice-file>.extraction.json`) with exactly this shape:

```json
{
  "vendor":         {"value": "Kaveri Office Supplies Pvt Ltd", "evidence": "Kaveri Office Supplies Pvt Ltd", "page": 1},
  "invoice_number": {"value": "KOS/2026/0412", "evidence": "Invoice No: KOS/2026/0412", "page": 1},
  "invoice_date":   {"value": "2026-03-12", "evidence": "Invoice Date: 12 March 2026", "page": 1},
  "currency":       {"value": "INR", "evidence": "Total INR 2,360.00", "page": 1},
  "subtotal":       {"value": "2000.00", "evidence": "Subtotal INR 2,000.00", "page": 1},
  "tax":            {"value": "360.00", "evidence": "GST @ 18% INR 360.00", "page": 1},
  "total":          {"value": "2360.00", "evidence": "Total INR 2,360.00", "page": 1}
}
```

Missing → `{"value": null, "evidence": null, "page": null}`. Never invent, calculate or
default a value. `evidence` must be copied verbatim from `document_text`.

### 3. Validate

```bash
python <skill-dir>/scripts/invoice.py check --pages <invoice-file>.pages.json \
  --extraction <invoice-file>.extraction.json --csv <ledger.csv>
```

Returns normalized `values`, `errors` (block approval), `warnings` (need the user's
acknowledgement) and `info`. See `references/validation_rules.md` for every rule.

### 4. Ask the user to review — this step is mandatory

Show the user a table: field | value | evidence (quote + page). Below it, list every error
and warning in plain words. If you can open the original file for them, point them to it.
Then ask them to compare each value against the document and to **approve, correct or
reject**.

- **Correction**: re-run `check` with one `--set` per changed field (no `--extraction`):
  ```bash
  python <skill-dir>/scripts/invoice.py check --pages <invoice-file>.pages.json \
    --set total=1126.13 --set invoice_date=2026-08-04 --csv <ledger.csv>
  ```
  Then show the updated table again and ask again.
- **Errors present** (`can_approve: false`): the record cannot be approved. Help the user
  correct the value, or reject. If the document itself is inconsistent (its printed total
  doesn't add up), recommend rejecting.
- **Reject**: don't export. Say so and move on.

Never approve on the user's behalf, never treat silence, "looks fine?" from yourself, or a
batch instruction like "process this folder" as approval. Each record needs the user's own
yes after they've seen its values and warnings.

### 5. Export (only after explicit approval)

```bash
python <skill-dir>/scripts/invoice.py export --review <invoice-file>.review.json \
  --csv <ledger.csv> --approved-by "<user's name>"
```

- If there are warnings, the command refuses. Add `--ack-warnings` only if the user has
  said they checked those specific warnings.
- The script re-validates before writing, refuses duplicates (same file, or same vendor +
  invoice number already in the ledger) and escapes spreadsheet formulas.

Report the result in one line: the ledger path and the row added.

## Batches

For several invoices, run steps 1–3 for each, then present them one at a time (or as one
table with a row per invoice, if the user prefers) and collect an explicit decision per
invoice before exporting any of them.

## Privacy

Everything runs locally. The scripts make no network calls; the only place invoice text
goes is your own context. Intermediate files (`*.pages.json`, `*.review.json`) sit next to
the invoice — offer to delete them after export if the user wants a clean folder.
