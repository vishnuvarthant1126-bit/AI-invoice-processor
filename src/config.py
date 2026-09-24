"""Runtime settings, read from environment variables (optionally a local .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover - dotenv is in requirements, but keep optional
    pass

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _decimal_or_none(raw: str | None) -> Decimal | None:
    if raw is None or not raw.strip():
        return None
    try:
        return Decimal(raw.strip())
    except InvalidOperation:
        return None


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    return int(raw) if raw.isdigit() else default


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    llm_provider: str = "rules"
    llm_model: str = ""
    llm_timeout_seconds: int = 60
    input_cost_per_mtok: Decimal | None = None
    output_cost_per_mtok: Decimal | None = None
    max_upload_mb: int = 10
    max_pdf_pages: int = 5
    tesseract_cmd: str = ""
    # Public demo: each browser session gets its own throwaway database, sample invoices are
    # one click away, and LLM calls per session are capped.
    demo_mode: bool = False
    demo_max_llm_calls: int = 10
    # Pages whose embedded text has fewer usable characters than this are OCR'd.
    min_page_text_chars: int = 40
    # Documents with fewer usable characters than this in total are not sent to the LLM.
    min_document_text_chars: int = 30
    # Characters of document text sent to the LLM (5 pages of invoice text fits easily).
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
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "invoices.db"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


def load_settings(**overrides) -> Settings:
    data_dir = Path(os.getenv("DATA_DIR", "data"))
    if not data_dir.is_absolute():
        data_dir = PROJECT_ROOT / data_dir
    values = dict(
        data_dir=data_dir,
        llm_provider=os.getenv("LLM_PROVIDER", "rules").strip().lower() or "rules",
        llm_model=os.getenv("LLM_MODEL", "").strip(),
        llm_timeout_seconds=_int("LLM_TIMEOUT_SECONDS", 60),
        input_cost_per_mtok=_decimal_or_none(os.getenv("LLM_INPUT_COST_PER_MTOK")),
        output_cost_per_mtok=_decimal_or_none(os.getenv("LLM_OUTPUT_COST_PER_MTOK")),
        max_upload_mb=_int("MAX_UPLOAD_MB", 10),
        max_pdf_pages=_int("MAX_PDF_PAGES", 5),
        tesseract_cmd=os.getenv("TESSERACT_CMD", "").strip(),
        demo_mode=os.getenv("DEMO_MODE", "").strip().lower() in {"1", "true", "yes", "on"},
        demo_max_llm_calls=_int("DEMO_MAX_LLM_CALLS", 10),
    )
    values.update(overrides)
    return Settings(**values)
