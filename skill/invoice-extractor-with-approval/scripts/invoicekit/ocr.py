"""Read text from a stored document, page by page.

* PDF pages with enough embedded (selectable) text use PyMuPDF text extraction.
* PDF pages with little/no embedded text are rendered to an image and OCR'd.
* PNG/JPEG uploads are OCR'd directly.

Every page records how its text was obtained, so the UI can show which pages needed OCR.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pymupdf as fitz  # PyMuPDF
from PIL import Image, ImageOps

from .config import Settings
from .models import PageText


class OCRUnavailable(RuntimeError):
    pass


@dataclass
class OCRResult:
    text: str
    confidence: float | None
    rotation: int = 0


OCRFunc = Callable[[Image.Image], OCRResult]


def usable_chars(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9]", text or ""))


def looks_garbled(text: str) -> bool:
    """True when most non-space characters are neither letters, digits nor common punctuation."""
    chars = [c for c in text if not c.isspace()]
    if len(chars) < 20:
        return False
    ok = sum(1 for c in chars if c.isalnum() or c in ".,:;-/#()%$€£₹@&'\"")
    return ok / len(chars) < 0.6


def tesseract_ocr(image: Image.Image, tesseract_cmd: str = "") -> OCRResult:
    """OCR with Tesseract. Auto-rotates using Tesseract OSD when it is confident."""
    try:
        import pytesseract
    except ImportError as exc:  # pragma: no cover
        raise OCRUnavailable("pytesseract is not installed") from exc
    if tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

    img = ImageOps.exif_transpose(image).convert("L")
    # Tesseract works best around 300 dpi; upscale small images (phone thumbnails etc.).
    if img.width < 1500:
        scale = 1500 / img.width
        img = img.resize((1500, int(img.height * scale)), Image.LANCZOS)

    rotation = 0
    try:
        osd = pytesseract.image_to_osd(img, output_type=pytesseract.Output.DICT)
        if osd.get("rotate") and float(osd.get("orientation_conf", 0)) > 2.0:
            rotation = int(osd["rotate"])
            img = img.rotate(-rotation, expand=True)
    except pytesseract.TesseractNotFoundError as exc:
        raise OCRUnavailable(
            "Tesseract is not installed or not on PATH (set TESSERACT_CMD in .env)."
        ) from exc
    except Exception:
        pass  # OSD fails on sparse pages; carry on without rotation

    try:
        data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT, config="--psm 3")
    except pytesseract.TesseractNotFoundError as exc:
        raise OCRUnavailable("Tesseract is not installed or not on PATH (set TESSERACT_CMD in .env).") from exc

    # Rebuild text with line structure from image_to_data so we only run Tesseract once.
    lines: dict[tuple[int, int, int], list[str]] = {}
    confs: list[float] = []
    for i, word in enumerate(data["text"]):
        if not word or not word.strip():
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append(word)
        try:
            c = float(data["conf"][i])
            if c >= 0:
                confs.append(c)
        except (TypeError, ValueError):
            pass
    text = "\n".join(" ".join(ws) for _, ws in sorted(lines.items()))
    conf = round(sum(confs) / len(confs), 1) if confs else None
    return OCRResult(text=text, confidence=conf, rotation=rotation)


def read_document_text(
    path: str | Path,
    mime_type: str,
    settings: Settings,
    ocr: OCRFunc | None = None,
) -> list[PageText]:
    """Return one PageText per page. OCR failures are recorded per page, not raised."""
    ocr = ocr or (lambda im: tesseract_ocr(im, settings.tesseract_cmd))
    pages: list[PageText] = []

    def run_ocr(img: Image.Image, page_no: int, embedded_hint: str = "") -> PageText:
        try:
            res = ocr(img)
        except OCRUnavailable as exc:
            return PageText(
                page_number=page_no, method="none", text=embedded_hint,
                char_count=usable_chars(embedded_hint), note=f"OCR unavailable: {exc}",
            )
        note = None
        if res.confidence is not None and res.confidence < 60:
            note = f"Low OCR confidence ({res.confidence:.0f}/100)"
        if looks_garbled(res.text):
            note = (note + "; " if note else "") + "OCR text looks garbled"
        return PageText(
            page_number=page_no, method="ocr", text=res.text, char_count=usable_chars(res.text),
            ocr_confidence=res.confidence, rotation_applied=res.rotation, note=note,
        )

    if mime_type == "application/pdf":
        with fitz.open(path) as doc:
            for i, page in enumerate(doc, start=1):
                embedded = page.get_text("text", sort=True) or ""
                if usable_chars(embedded) >= settings.min_page_text_chars and not looks_garbled(embedded):
                    pages.append(
                        PageText(page_number=i, method="embedded", text=embedded.strip(),
                                 char_count=usable_chars(embedded))
                    )
                    continue
                pix = page.get_pixmap(dpi=settings.ocr_dpi)
                img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                pages.append(run_ocr(img, i, embedded.strip()))
    else:
        with Image.open(path) as im:
            im.load()
            pages.append(run_ocr(im, 1))
    return pages


def document_text_for_llm(pages: list[PageText], max_chars: int) -> tuple[str, bool]:
    """Join pages with explicit page markers. Returns (text, truncated)."""
    parts = [f"=== Page {p.page_number} ===\n{p.text.strip()}" for p in pages]
    text = "\n\n".join(parts)
    if len(text) > max_chars:
        return text[:max_chars], True
    return text, False
