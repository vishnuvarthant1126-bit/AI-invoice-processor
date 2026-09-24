# Portfolio kit: AI Invoice Processor

Copy-ready text for your portfolio site, résumé and LinkedIn. Replace `https://vishnu-invoice-ai.streamlit.app` once the demo is deployed. Every claim below matches what's in the repo; keep it that way if you edit.

---

## Project card (short)

**AI Invoice Processor**. Upload an invoice PDF or scan. The app OCRs it, extracts the key fields with an LLM, checks them with deterministic rules, and routes every record through human review before export.

`Python` `Streamlit` `Gemini / Claude` `LLM structured output` `Tesseract OCR` `PyMuPDF` `Pydantic` `SQLite` `pytest` `GitHub Actions`

[Live demo](https://vishnu-invoice-ai.streamlit.app) · [Code](https://github.com/vishnuvarthant1126-bit/ai-invoice-processor)

Thumbnail: `docs/demo.gif` (animated) or `docs/screenshots/04_review_scan_mismatch.png` (still).

---

## Case study (long)

### The problem

Typing invoice data into spreadsheets or accounting tools is slow and error-prone. "Just ask an LLM" isn't safe for financial data either: models can misread a total, guess a missing field, or produce malformed output. I wanted a system where AI does the reading, but nothing reaches the export without verification.

### What I built

A Streamlit app with a six-stage pipeline: **upload → read text → extract → validate → human review → export**.

- **Reading text.** Digital PDFs use their embedded text layer (PyMuPDF). Any page with too little text is rendered at 300 dpi and OCR'd with Tesseract, with automatic rotation correction. Each page records how its text was obtained.
- **Extraction.** The LLM sits behind a small adapter (Gemini or OpenAI via strict JSON schema, Claude via forced tool use, or an offline regex baseline). It returns seven fields, each with a quoted evidence snippet and page number. The prompt is versioned in its own file. Timeouts, API errors, refusals and schema violations become a `failed` status, never data.
- **Validation.** Plain Python rules check for missing fields, unparseable or ambiguous dates, negative amounts, unsupported currencies, and subtotal + tax ≠ total (with a 0.02 rounding tolerance and a separate "unresolved" warning when discounts or shipping appear). They also flag duplicates of approved invoices, and evidence the model quoted that doesn't exist in the document.
- **Human review.** The original document sits beside editable fields, evidence and warnings. Errors block approval, and warnings must be acknowledged. Approved records are locked; changing one means reopening it, which adds a revision. The original AI output is never overwritten.
- **Export.** Only approved records go to CSV, with spreadsheet formula-injection escaping.

### Engineering decisions I'd highlight in an interview

- **Money is `Decimal`, and ambiguous input is refused, not guessed.** `2.000` could be 2 or 2000 depending on the country, and `03/04/2026` could be March or April. Both are flagged for a human.
- **The LLM is never trusted on its own.** Deterministic checks, evidence verification and mandatory review form the safety boundary, not the model's self-reported confidence.
- **Status transitions are enforced in code.** A failed extraction can't be approved by accident.
- **The evaluation is honest.** It uses a held-out split, per-field exact match, document-level accuracy, review rate, timing and cost, and every percentage is reported with its sample size.
- **The public demo is safe to share.** Each visitor gets an isolated temporary sandbox, and LLM calls are capped per session.

### Results

- 104 automated tests (validation rules, OCR fallback, malformed model output, approval persistence, CSV export, UI smoke tests), running in GitHub Actions.
- Offline baseline extractor on 12 synthetic invoices: 96.4% field accuracy (81/84). On the 5 held-out invoices: 91.4% (32/35). Every miss was a *missing* value that the app flagged for review; nothing was invented.
- *(After you run `python -m src.evaluate --provider gemini --split holdout`, add: "Gemini on the held-out set: X% (k/n)". Don't publish an LLM number you haven't measured.)*

### What I'd build next

Line-item extraction, a larger and more diverse real-world test set, multi-user accounts with roles, Postgres + object storage, and measuring review time against manual entry time.

---

## Résumé bullets (pick 2–3)

- Built an AI invoice-processing app (Python, Streamlit, LLM structured output, Tesseract OCR) that extracts invoice fields from digital and scanned PDFs/images, validates them with deterministic rules and routes every record through human review before CSV export.
- Designed LLM safety controls: a strict JSON schema with evidence quotes, checks that the quoted evidence exists in the document, `Decimal` money handling, and enforced status transitions, so missing or uncertain values are never silently accepted.
- Wrote an evaluation harness (held-out split, per-field and document-level accuracy, review rate, latency, cost) and 104 pytest tests covering OCR fallback, malformed model output and approval persistence, run in GitHub Actions CI.
- Deployed a public demo on Streamlit Community Cloud with per-visitor sandboxes and per-session LLM cost caps.

---

## LinkedIn post (draft)

> I built an AI invoice processor, and the most interesting part wasn't the AI.
>
> Upload a PDF or a phone photo of an invoice. The app reads it (OCR for scans), an LLM extracts vendor, invoice number, date, currency, subtotal, tax and total, and then plain Python checks the result: does subtotal + tax actually equal the total? Is the date real? Is this a duplicate? Does the text the model quoted as evidence even exist in the document?
>
> Nothing gets exported until a person reviews it, and every correction is kept next to what the AI originally said.
>
> A few things I learned:
> • "2.000" means 2 in one country and 2000 in another. The app refuses to guess.
> • Structured output makes the model's answer parseable, not correct. You still need checks.
> • An honest evaluation (with sample sizes!) is more convincing than a big accuracy number.
>
> Live demo: https://vishnu-invoice-ai.streamlit.app
> Code: https://github.com/vishnuvarthant1126-bit/ai-invoice-processor
>
> #AI #LLM #Python #OCR #DocumentAI

---

## GitHub repo settings

- **Description:** AI invoice extraction with OCR, LLM structured output, deterministic validation and human-in-the-loop review. Live Streamlit demo.
- **Website:** your live demo URL
- **Topics:** `llm` `ocr` `document-ai` `invoice-processing` `streamlit` `tesseract` `pydantic` `human-in-the-loop` `python`
- **Pin it** on your GitHub profile (Profile → Customize your pins).
