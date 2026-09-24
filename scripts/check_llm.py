"""Check that your LLM settings work before deploying: runs 2 sample invoices through the
configured provider (from .env) and prints what came back.

    python scripts/check_llm.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import load_settings  # noqa: E402
from src.extract import extract_invoice  # noqa: E402
from src.ocr import document_text_for_llm, read_document_text  # noqa: E402

settings = load_settings()
print(f"Provider: {settings.llm_provider}   Model: {settings.llm_model or '(not set)'}")
ok = True
for name, mime in (("inv_001.pdf", "application/pdf"), ("inv_008.jpg", "image/jpeg")):
    pages = read_document_text(ROOT / "data" / "samples" / name, mime, settings)
    text, _ = document_text_for_llm(pages, settings.max_llm_text_chars)
    t0 = time.perf_counter()
    out = extract_invoice(text, settings=settings)
    print(f"\n{name}: {'OK' if out.ok else 'FAILED'} in {time.perf_counter() - t0:.1f}s "
          f"(tokens in/out: {out.meta.input_tokens}/{out.meta.output_tokens})")
    if out.ok:
        for field, f in out.raw.model_dump().items():
            print(f"  {field:15} {str(f['value']):32} evidence p{f['page']}: {f['evidence']!r}")
    else:
        ok = False
        print(f"  {out.error_kind}: {out.error}")
sys.exit(0 if ok else 1)
