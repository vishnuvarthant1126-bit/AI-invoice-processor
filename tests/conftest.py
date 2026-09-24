from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pymupdf
import pytest
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import load_settings  # noqa: E402
from src.providers.base import ProviderResponse  # noqa: E402
from src.storage import Store  # noqa: E402

INVOICE_LINES = [
    "Acme Widgets Ltd",
    "INVOICE",
    "Invoice No: INV-1001",
    "Invoice Date: 2026-03-12",
    "Subtotal USD 2,000.00",
    "Tax 18% USD 360.00",
    "Total USD 2,360.00",
]


@pytest.fixture
def settings(tmp_path):
    return load_settings(data_dir=tmp_path / "data", llm_provider="rules", llm_model="")


@pytest.fixture
def store(settings):
    return Store(settings.db_path)


def make_text_pdf(lines=INVOICE_LINES, pages: int = 1) -> bytes:
    doc = pymupdf.open()
    for _ in range(pages):
        page = doc.new_page()
        y = 72
        for line in lines:
            page.insert_text((72, y), line, fontsize=12)
            y += 20
    return doc.tobytes()


def make_text_image(lines=INVOICE_LINES, fmt: str = "PNG") -> bytes:
    img = Image.new("RGB", (1400, 900), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=40)
    except TypeError:  # older Pillow
        font = ImageFont.load_default()
    for i, line in enumerate(lines):
        draw.text((60, 60 + i * 70), line, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def make_image_only_pdf(lines=INVOICE_LINES) -> bytes:
    """A 'scanned' PDF: the page is a picture, with no selectable text."""
    png = make_text_image(lines)
    doc = pymupdf.open()
    page = doc.new_page(width=700, height=450)
    page.insert_image(page.rect, stream=png)
    return doc.tobytes()


class FakeProvider:
    """Returns canned text, or raises, to exercise the extraction error paths."""

    name = "fake"
    model = "fake-1"

    def __init__(self, payload=None, text: str | None = None, exc: Exception | None = None,
                 input_tokens=1000, output_tokens=200):
        self.payload, self.text, self.exc = payload, text, exc
        self.input_tokens, self.output_tokens = input_tokens, output_tokens
        self.calls = 0

    def extract_json(self, system_prompt, document_text, schema, timeout):
        self.calls += 1
        if self.exc:
            raise self.exc
        text = self.text if self.text is not None else json.dumps(self.payload)
        return ProviderResponse(text=text, model=self.model, input_tokens=self.input_tokens,
                                output_tokens=self.output_tokens)


def field(value, evidence=None, page=1):
    return {"value": value, "evidence": evidence if evidence is not None else value, "page": page}


def good_payload(**overrides):
    p = {
        "vendor": field("Acme Widgets Ltd"),
        "invoice_number": field("INV-1001", "Invoice No: INV-1001"),
        "invoice_date": field("2026-03-12", "Invoice Date: 2026-03-12"),
        "currency": field("USD", "Subtotal USD 2,000.00"),
        "subtotal": field("2000.00", "Subtotal USD 2,000.00"),
        "tax": field("360.00", "Tax 18% USD 360.00"),
        "total": field("2360.00", "Total USD 2,360.00"),
    }
    p.update(overrides)
    return p
