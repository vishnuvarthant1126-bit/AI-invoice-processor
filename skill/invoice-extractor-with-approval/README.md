# Invoice Extractor with Human Approval

An agent skill (SKILL.md) for Claude Code, Codex, Cursor and other agents that support skills.

Drop in invoice PDFs, scans or phone photos. Your agent pulls out vendor, invoice number,
date, currency, subtotal, tax and total, quotes where it found each one, and a deterministic
checker catches what LLMs get wrong: totals that don't add up, ambiguous dates like
03/04/2026, misread amounts, duplicate invoices, quotes that aren't actually in the document.
You review, correct and approve each invoice; only approved records go into the CSV.

- Works offline. No API key, no per-call cost; your agent does the reading.
- OCR fallback for scanned pages (Tesseract), auto-rotation for sideways photos.
- Handles European and Indian number formats; never guesses ambiguous ones.
- CSV is append-only, duplicate-safe and formula-injection safe.

Requirements: Python 3.10+, `pip install -r requirements.txt`, Tesseract for scans.

Based on the open-source AI-invoice-processor by Vishnu Varthan T (MIT):
https://github.com/vishnuvarthant1126-bit/AI-invoice-processor
