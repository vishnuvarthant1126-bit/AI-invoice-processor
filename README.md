# AI Invoice Processor

[![tests](https://github.com/vishnuvarthant1126-bit/AI-invoice-processor/actions/workflows/tests.yml/badge.svg)](https://github.com/vishnuvarthant1126-bit/AI-invoice-processor/actions/workflows/tests.yml)
[![Live demo](https://static.streamlit.io/badges/streamlit_badge_black_white.svg)](https://vishnu-invoice-ai.streamlit.app)
![Python 3.11](https://img.shields.io/badge/python-3.11-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

A Streamlit app that reads an invoice (PDF, PNG or JPEG), extracts seven header fields with an LLM, checks them with deterministic rules, and makes a person review, correct and approve every record before it can be exported to CSV.

**[▶ Try the live demo](https://vishnu-invoice-ai.streamlit.app)**: pick a sample invoice, process it, fix a wrong total, approve, export.

![Demo: a scanned invoice is OCR'd, a wrong total is blocked, corrected and approved](docs/demo.gif)

**Highlights**

- OCR fallback per page: digital PDFs use embedded text, and scanned pages go through Tesseract with auto-rotation.
- LLM extraction behind a swappable adapter (Gemini, Claude, OpenAI, or an offline baseline), with a strict JSON schema, quoted evidence, and a versioned prompt.
- Nothing is invented or auto-approved. Missing values stay `null`, the model's quotes are checked against the document, and the arithmetic, duplicate and date rules block approval.
- An append-only review history keeps the original AI output next to every human correction.
- It's measured: an evaluation harness with a held-out split, per-field accuracy and sample sizes, plus 104 tests in CI.

## What it does

```mermaid
flowchart LR
    U[Upload<br/>PDF/PNG/JPEG] --> C{File checks<br/>type, size, pages,<br/>corrupt, duplicate}
    C -- bad --> E[Error message<br/>nothing stored]
    C -- ok --> S[(data/uploads/&lt;uuid&gt;)]
    S --> T[Read text per page<br/>PyMuPDF embedded text<br/>→ Tesseract OCR if sparse]
    T -- too little text --> R
    T --> X[LLM extraction<br/>provider adapter,<br/>strict JSON schema,<br/>versioned prompt]
    X -- timeout / API error /<br/>malformed / refusal --> F[failed<br/>retry or manual entry]
    X --> V[Deterministic rules<br/>missing, dates, negatives,<br/>currency, arithmetic,<br/>duplicates, evidence]
    V --> R[review_required]
    F --> R
    R -- correct / approve / reject --> A[approved<br/>locked snapshot]
    A -- reopen --> R
    A --> CSV[CSV export]
    DB[(SQLite: documents, pages,<br/>extractions, warnings, reviews)] -.- T & X & V & R & A
```

Fields: `vendor`, `invoice_number`, `invoice_date`, `currency`, `subtotal`, `tax`, `total`. Missing values are always `null`; money is `Decimal`.

Out of scope for v1: accounts/roles, line items, other document types, accounting integrations, payments, automatic approval.

## Setup

Requires **Python 3.11+** and the **Tesseract** OCR executable.

### 1. Install Tesseract

| OS | Command |
|---|---|
| macOS (Homebrew) | `brew install tesseract` |
| Ubuntu / Debian | `sudo apt-get install -y tesseract-ocr` |
| Windows | Install from the [UB Mannheim build](https://github.com/UB-Mannheim/tesseract/wiki), then set `TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe` in `.env` if it's not on PATH |

Check it works: `tesseract --version`

### 2. Install the app

```bash
cd invoice-processor
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
```

### 3. Choose an extractor (edit `.env`)

| `LLM_PROVIDER` | Needs | Notes |
|---|---|---|
| `rules` (default) | nothing | Offline regex baseline, **not an LLM**. Lets you run the whole app, demo, tests and evaluation without a key. |
| `gemini` | `GEMINI_API_KEY`, `LLM_MODEL` | Google Gemini via its OpenAI-compatible endpoint. There's a free tier (free-tier content may be used by Google to improve its products, so use it for samples only). |
| `anthropic` | `ANTHROPIC_API_KEY`, `LLM_MODEL` | Structured output via a forced tool call. |
| `openai` | `OPENAI_API_KEY`, `LLM_MODEL` | Structured Outputs (`json_schema`, strict). `OPENAI_BASE_URL` points it at any OpenAI-compatible server. |

Set `LLM_MODEL` to a current model ID from your provider's model list (e.g. `gemini-3.5-flash-lite` or `claude-haiku-4-5`). Check the settings work with `python scripts/check_llm.py`, which runs two samples and prints the fields. Optionally set `LLM_INPUT_COST_PER_MTOK` / `LLM_OUTPUT_COST_PER_MTOK` (USD per million tokens) so cost is reported; if they're blank, cost shows as "not available" rather than a guess.

**Privacy:** with `anthropic` or `openai`, the invoice's extracted **text** (not the file) is sent to that provider's API. Files, database and exports stay in `data/`, which is git-ignored.

### 4. Run

```bash
streamlit run app.py
```

Open http://localhost:8501. Try the files in `data/samples/` (and `data/samples/bad/` for the error handling).

## Using it

1. **Upload**: pick a file. The app checks the type (by content, not just the extension), size (≤ 10 MB), PDF page count (≤ 5), password protection and corruption, then shows a preview. **Process invoice** stores it as `data/uploads/<random-id>.<ext>`; the uploaded filename is kept only as a label. Uploading the exact same bytes again opens the existing document instead of creating a copy.
2. **Review**: the original document is on the left, with a **Raw text (debug)** section showing each page's text and whether it came from the PDF or OCR. On the right are the editable fields; under each one are the AI's original value, its quoted evidence and page, and any warnings.
   - **Save correction** stores a new revision and re-runs the checks.
   - **Approve** needs the "I compared every value…" box ticked, no ❌ errors left, and the "I have checked the warnings" box ticked if there are ⚠️ warnings.
   - **Reject** needs a reason.
   - Approved records are read-only. **Reopen for review** (with a reason) adds a new revision; the earlier approval stays in the history.
   - If extraction failed, use **Retry extraction** or type the values in and save. A failed document can never be approved directly.
3. **Records & export**: approved records and **Download approved invoices (CSV)**.
4. **Evaluation**: run and view accuracy reports.

### What the checks do

| Rule | Severity | Effect |
|---|---|---|
| Vendor, invoice number, date, currency or total missing | error | blocks approval |
| Subtotal or tax missing | warning | needs acknowledgement (total can't be fully checked) |
| Date unparseable or ambiguous (`03/04/2026`) | error | value left empty; original text kept in the raw extraction |
| Date before 2000 or > 60 days ahead / in the future | error / warning | |
| Amount negative, unparseable or ambiguous (`2.000`) | error | |
| Currency not a supported ISO code | error | |
| \|subtotal + tax − total\| > 0.02 | error | "arithmetic mismatch" – correct the misread value or reject |
| …and a discount/shipping/freight/etc. line with an amount is present | warning | "unresolved total" – v1 doesn't model those lines |
| More than one currency mentioned | warning | amounts are never converted or added across currencies |
| Same vendor + invoice number already approved | error | not overwritten; reject or correct |
| AI value has no evidence, or the evidence isn't in the document text | warning | reviewer checks the document |
| OCR confidence < 60 or garbled text | warning | |
| Too little readable text | error | the LLM is **not** called; enter values manually or reject |

## Demo

- **Live:** [https://vishnu-invoice-ai.streamlit.app](https://vishnu-invoice-ai.streamlit.app) runs in *demo mode*. Each visitor gets a private, temporary sandbox and a one-click sample picker, and LLM calls are capped per session. Deploy your own copy with [DEPLOY.md](DEPLOY.md).
- **Locally in demo mode:** `DEMO_MODE=1 streamlit run app.py`
- **In the browser:** upload `inv_001.pdf` → approve. Upload `inv_008.jpg` (a photographed scan), change the total to `1162.13`, **Save correction** to see the arithmetic error block approval, then put it back to `1126.13` and approve. Reopen it, re-approve, and download the CSV. `inv_011.png` shows a missing date plus a printed total that doesn't add up, which you should reject.
- **Headless:** `python scripts/demo.py` runs the same story against a temporary database and prints the CSV.

Screenshots from an automated browser run are in [`docs/screenshots/`](docs/screenshots). To repeat that run: `pip install playwright`, start the app on an empty database, then `python scripts/ui_smoke_test.py`.

## Use it as an agent skill

[`skill/invoice-extractor-with-approval/`](skill/invoice-extractor-with-approval) packages the same OCR, parsing and validation rules as a SKILL.md skill for Claude Code, Codex, Cursor and other agents that support skills. The agent reads the invoice and proposes the fields; the scripts run every deterministic check, and nothing is written to the CSV until the user approves. No API key is needed. See its [SKILL.md](skill/invoice-extractor-with-approval/SKILL.md).

## Tests

```bash
python -m pytest -q
```

104 tests cover:

- **Validation:** rounding tolerance, missing/negative/invalid values, duplicates, the discount/shipping case, evidence checks.
- **Parsing:** European, Indian and ambiguous number formats; ambiguous dates.
- **Uploads:** corrupt, empty, renamed or oversized files; the page limit; path-traversal filenames; duplicates.
- **OCR fallback:** digital PDFs skip OCR; scanned PDF pages and images use it; missing Tesseract goes to manual review without calling the LLM. Two tests run real Tesseract on the shipped scans.
- **Malformed model output:** bad JSON, extra keys, wrong shapes, timeouts, API errors, refusals, missing config. A failed extraction can't be approved.
- **Provider adapters:** tested with fake Anthropic and OpenAI clients, including Gemini's endpoint and the JSON-mode fallback.
- **Review persistence:** correct → approve → a fresh `Store` on the same file still has it, with the AI value preserved; reopen history.
- **CSV export:** approved only, stable columns, formula escaping.
- **UI:** every page renders, the demo sandbox is isolated, and the demo falls back to the offline extractor when the LLM is unavailable (Streamlit `AppTest`).

Tests don't need network access or an API key.

## Evaluation

```bash
python -m src.evaluate --split holdout            # uses LLM_PROVIDER from .env
python -m src.evaluate --provider rules --split all
```

This processes every sample in a throwaway database. It compares the extracted values, **before any human correction**, with `data/ground_truth.csv`. It reports per-field exact match, documents with all fields correct, review/flag/block rates, failures, processing time and API cost, always with the sample size. It also lists error types (`missing_value`, `wrong_value`, `invented_value`) and writes `reports/eval_<provider>_<split>.md|json`.

### Measured results (2026-09-24, offline `rules` baseline, not an LLM)

| Split | Field accuracy | All 7 fields correct | Flagged with warnings | Blocked until corrected | Mean time/doc |
|---|---|---|---|---|---|
| holdout | 91.4% (32/35) | 60.0% (3/5) | 60.0% (3/5) | 60.0% (3/5) | ~0.9 s |
| dev | 100% (49/49) | 100% (7/7) | 42.9% (3/7) | 28.6% (2/7) | ~0.9 s |
| all | 96.4% (81/84) | 83.3% (10/12) | 50.0% (6/12) | 41.7% (5/12) | ~0.9 s (OCR pages ~2–3 s, digital PDFs ~0.02 s) |

Manual review was required for 100% of documents, by policy. The extractor made no extraction failures and invented no values. All 3 wrong fields were *missing* values, and each one raised a warning, so none could be approved unnoticed. API cost: not applicable to the offline baseline.

**Read these numbers with care.** The sample is tiny (n = 12). The invoices are synthetic, and the regex baseline was written by the same author who generated them, tuned on the 7 `dev` files. Even the 5 `holdout` files follow the same generator's layouts, so these results say nothing about real-world accuracy. **No LLM was evaluated here**, because no API key was available in the build environment. To get real LLM numbers, set `LLM_PROVIDER`/`LLM_MODEL`/key and run `python -m src.evaluate --split holdout`. Don't tune the prompt against the holdout files.

### Sample invoices and ground truth

`scripts/make_samples.py` generates 12 fictional invoices plus 3 broken files:

- 8 digital PDFs, one of them 2 pages
- 2 noisy, skewed PNG scans
- 1 photo-like rotated JPEG
- 1 image-only (scanned) PDF

They cover different layouts, European number formatting, a missing invoice number, a missing date, discount + shipping, zero tax, a bare `$` with no currency code (ground truth `currency` = null), two intentionally inconsistent totals, and formula-like text for the CSV escaping test.

`data/ground_truth.csv` has one row per file, with a `split` column (`dev` = 7 / `holdout` = 5). Values were written from the generator's specification and then checked by eye against every rendered file. **The `verified_by` column says "human sign-off pending": please confirm the values yourself before relying on the evaluation.** Note that the answer key itself contains `=SUM(A1)-7` (the test value); open it in a text editor rather than a spreadsheet.

## Project layout

```
app.py                      Streamlit UI (upload, review, records/export, evaluation)
prompts/extraction_v1.md    versioned extraction prompt (version in front matter)
src/config.py               settings from env/.env
src/models.py               Pydantic data contract + status transitions
src/ingest.py               upload checks, safe storage, previews
src/ocr.py                  per-page text: embedded text or Tesseract OCR fallback
src/extract.py              extract_invoice(document_text) -> ExtractionOutcome
src/providers/              LLM adapters: anthropic, openai, rules (offline baseline)
src/normalize.py            careful Decimal/date parsing (refuses to guess)
src/validate.py             deterministic rules
src/pipeline.py             upload → text → extract → validate → review_required
src/review.py               save / approve / reject / reopen (append-only revisions)
src/storage.py              SQLite persistence
src/export.py               CSV export with formula escaping
src/evaluate.py             accuracy evaluation against the answer key
scripts/make_samples.py     regenerate synthetic samples + answer key
scripts/demo.py             headless end-to-end demo
scripts/reset_data.py       delete local database and uploads
scripts/check_llm.py        check your LLM key/model on 2 samples
scripts/ui_smoke_test.py    optional Playwright browser run through the UI
tests/                      pytest suite
packages.txt                apt packages for Streamlit Community Cloud (Tesseract)
.streamlit/                 Streamlit config + secrets template for the hosted demo
.github/workflows/tests.yml CI: tests + held-out evaluation on every push
DEPLOY.md                   GitHub + live demo deployment steps
docs/PORTFOLIO.md           portfolio card, case study, résumé bullets
```

### Data model

SQLite tables:

- `documents`: id, filename, sha256, stored path, status, timestamps.
- `pages`: text per page, method, OCR confidence.
- `extractions`: every attempt, with provider, model, prompt version, the raw validated JSON with evidence, the normalized values, the raw provider response, error, timing, tokens and cost. Never updated.
- `warnings`: per stage (extraction / review).
- `reviews`: append-only revisions with values, per-field `original → corrected` changes, acknowledged warnings, reason and reviewer.

Statuses are `uploaded → text_ready → extracted → review_required → approved | rejected`, plus `failed`. Allowed transitions are enforced in `src/models.py`; for example, `failed → approved` raises an error.

## Design decisions (made where the brief left room)

- **Approval gate.** ❌ errors block approval. ⚠️ warnings need an explicit acknowledgement. The reviewer must always confirm they compared the values with the original document. An inconsistent *document* (e.g. a printed total that's wrong) is meant to be rejected, not approved with an override.
- **Evidence check.** The model's quoted evidence must appear in the document text (whitespace/case-insensitive). If it doesn't, the value is flagged, which catches hallucinated snippets.
- **Currency.** Only an ISO code or an unambiguous symbol counts. A bare `$` stays `null`, and the reviewer supplies it.
- **Ambiguity.** `2,000` is read as 2000, but `2.000` is flagged as ambiguous. `25/12/2026` parses, but `03/04/2026` is flagged. The model is told to return ambiguous dates as printed.
- **OCR.** A PDF page with fewer than 40 letters/digits of embedded text is rendered at 300 dpi and OCR'd, with Tesseract OSD auto-rotation. If the whole document has fewer than 30 usable characters, the LLM isn't called.
- **Duplicates.** Exact file duplicates are detected by SHA-256 at upload. Vendor + invoice-number duplicates are checked against *approved* records (case/whitespace-insensitive).
- **Structured output.** Anthropic uses a forced tool call and OpenAI uses strict `json_schema`. Either way the response is re-validated with Pydantic (`extra="forbid"`), so a schema violation is a failure, never data.
- **Retries.** SDK retries are set to 1. The timeout is `LLM_TIMEOUT_SECONDS` (default 60). A timeout sets the document to `failed` with a Retry button.
- **Reviewer identity.** It's a single local user, so the reviewer is recorded as `local-user`.

## Known limitations

- **No LLM results yet.** The Gemini, Anthropic and OpenAI adapters are unit-tested against fake SDK clients, but they haven't been called against the live APIs from this build environment (no key). Run `python scripts/check_llm.py` after setting a key, then the held-out evaluation.
- The `rules` extractor is a brittle baseline for demos and tests. For example, it misses vendors without a company suffix, labels like "HST", and invoice numbers that start with symbols.
- Only 7 header fields. No line items, due dates, tax IDs, credit notes (negative amounts are blocked) or multi-currency invoices.
- A single `subtotal + tax = total` model. Discounts, shipping, rounding and deposits produce an "unresolved total" warning instead of being reconciled.
- OCR is English-only by default (`eng` traineddata). Handwriting, very low-resolution photos and heavy skew beyond what Tesseract OSD fixes will produce poor text, which shows up as warnings, missing values or `insufficient_text`.
- Keyword checks (discount/shipping, multiple currencies) are English-centric heuristics.
- No authentication, and the design assumes a single user. SQLite and local files aren't encrypted. The Streamlit server should only be run on localhost.
- Evaluation numbers come from 12 synthetic invoices and are not evidence of production accuracy. Human review time vs. manual entry wasn't measured.

## Verified environment

Python 3.11.15, Tesseract 5.3.4, and the package versions pinned in `requirements.txt` (Streamlit 1.64, PyMuPDF 1.28.2, Pydantic 2.13). Everything was verified on Linux with `pytest` (104 passed), `scripts/demo.py`, and an automated Chromium run through the Streamlit UI: upload, rejected broken file, approve, correct a mismatch, reopen, CSV download, evaluation.
