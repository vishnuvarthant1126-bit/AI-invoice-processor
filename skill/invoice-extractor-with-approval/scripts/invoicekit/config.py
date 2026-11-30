"""Settings for the agent-skill version. No API keys: the agent itself does the extraction."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from decimal import Decimal


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    return int(raw) if raw.isdigit() else default


@dataclass(frozen=True)
class Settings:
    max_upload_mb: int = 10
    max_pdf_pages: int = 5
    tesseract_cmd: str = ""
    min_page_text_chars: int = 40
    min_document_text_chars: int = 30
    max_llm_text_chars: int = 40_000
    ocr_dpi: int = 300
    amount_tolerance: Decimal = Decimal("0.02")
    supported_currencies: frozenset[str] = field(
        default_factory=lambda: frozenset(
            "USD EUR GBP INR SGD AUD CAD NZD JPY CNY HKD CHF SEK NOK DKK MYR IDR THB PHP VND "
            "KRW AED SAR ZAR BRL MXN".split()
        )
    )

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


def load_settings() -> Settings:
    return Settings(
        max_upload_mb=_int("INVOICE_MAX_UPLOAD_MB", 10),
        max_pdf_pages=_int("INVOICE_MAX_PDF_PAGES", 5),
        tesseract_cmd=os.getenv("TESSERACT_CMD", "").strip(),
    )
