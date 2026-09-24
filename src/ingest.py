"""Upload checks, safe storage, and previews.

Files are identified by content (magic bytes), not by their name or the browser-supplied
MIME type, and are stored as ``data/uploads/<random id>.<ext>``. The original filename is
kept only as display metadata.
"""
from __future__ import annotations

import hashlib
import io
import uuid
from dataclasses import dataclass
from pathlib import Path

import pymupdf as fitz  # PyMuPDF
from PIL import Image, UnidentifiedImageError

from .config import Settings
from .models import UploadedDocument

ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}
MAX_IMAGE_PIXELS = 60_000_000  # guards against decompression bombs
EXT_FOR_MIME = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg"}


class UploadError(ValueError):
    """A user-facing, recoverable problem with an uploaded file."""


@dataclass
class CheckedFile:
    mime_type: str
    page_count: int
    sha256: str


def sniff_mime(data: bytes) -> str | None:
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def check_upload(data: bytes, filename: str, settings: Settings) -> CheckedFile:
    """Validate an upload. Raises UploadError with a message suitable for the UI."""
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise UploadError(f"Unsupported file type '{ext or '(none)'}'. Upload a PDF, PNG, or JPEG.")
    if not data:
        raise UploadError("The file is empty.")
    if len(data) > settings.max_upload_bytes:
        raise UploadError(
            f"The file is {len(data) / 1_048_576:.1f} MB; the limit is {settings.max_upload_mb} MB."
        )
    mime = sniff_mime(data)
    if mime is None:
        raise UploadError("The file content is not a valid PDF, PNG, or JPEG (it may be corrupt or renamed).")
    expected = "application/pdf" if ext == ".pdf" else ("image/png" if ext == ".png" else "image/jpeg")
    if mime != expected:
        raise UploadError(f"The file extension is {ext} but its content is {mime}. Rename or re-export it.")

    if mime == "application/pdf":
        try:
            doc = fitz.open(stream=data, filetype="pdf")
        except Exception as exc:  # PyMuPDF raises several error types for broken files
            raise UploadError(f"The PDF could not be opened (corrupt?): {exc}") from None
        with doc:
            if doc.needs_pass or doc.is_encrypted:
                raise UploadError("The PDF is password-protected. Remove the password and upload again.")
            pages = doc.page_count
            if pages == 0:
                raise UploadError("The PDF has no pages.")
            if pages > settings.max_pdf_pages:
                raise UploadError(f"The PDF has {pages} pages; the limit is {settings.max_pdf_pages}.")
            try:
                doc.load_page(0).get_pixmap(dpi=20)  # prove the first page actually renders
            except Exception as exc:
                raise UploadError(f"The PDF could not be rendered (corrupt?): {exc}") from None
    else:
        pages = 1
        try:
            with Image.open(io.BytesIO(data)) as im:
                if im.width * im.height > MAX_IMAGE_PIXELS:
                    raise UploadError("The image resolution is too large (over 60 megapixels).")
                im.load()  # full decode catches truncated files that verify() misses
        except UploadError:
            raise
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise UploadError(f"The image could not be read (corrupt or truncated?): {exc}") from None
    return CheckedFile(mime_type=mime, page_count=pages, sha256=hashlib.sha256(data).hexdigest())


def store_upload(data: bytes, filename: str, checked: CheckedFile, settings: Settings) -> UploadedDocument:
    """Write the bytes under a generated ID. The uploaded filename is never used as a path."""
    doc_id = uuid.uuid4().hex
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    path = settings.uploads_dir / f"{doc_id}{EXT_FOR_MIME[checked.mime_type]}"
    path.write_bytes(data)
    # Keep only a display-safe basename; path components from the browser are discarded.
    display_name = Path(str(filename).replace("\\", "/")).name[:200] or "upload"
    return UploadedDocument(
        id=doc_id,
        original_filename=display_name,
        stored_path=str(path),
        sha256=checked.sha256,
        mime_type=checked.mime_type,  # type: ignore[arg-type]
        size_bytes=len(data),
        page_count=checked.page_count,
    )


def render_preview(path: str | Path, mime_type: str, page_number: int = 1, dpi: int = 110) -> bytes:
    """Return PNG bytes for one page (1-based) of a stored document."""
    path = Path(path)
    if mime_type == "application/pdf":
        with fitz.open(path) as doc:
            pix = doc.load_page(page_number - 1).get_pixmap(dpi=dpi)
            return pix.tobytes("png")
    with Image.open(path) as im:
        from PIL import ImageOps

        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((1400, 1800))
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()
