import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from src.ingest import UploadError, check_upload, store_upload
from src.ocr import OCRResult, OCRUnavailable, read_document_text
from src.pipeline import ingest_bytes, process_document
from src.review import load_state

from .conftest import FakeProvider, good_payload, make_image_only_pdf, make_text_image, make_text_pdf

HAS_TESSERACT = shutil.which("tesseract") is not None


# ---------------------------------------------------------------- upload checks
@pytest.mark.parametrize("data,name,fragment", [
    (b"", "a.pdf", "empty"),
    (b"hello", "a.txt", "Unsupported file type"),
    (b"not a pdf at all", "a.pdf", "not a valid PDF"),
    (b"%PDF-1.7\n garbage", "a.pdf", "could not be"),
])
def test_bad_uploads_are_rejected_with_message(settings, data, name, fragment):
    with pytest.raises(UploadError, match=fragment):
        check_upload(data, name, settings)


def test_truncated_image_rejected(settings):
    png = make_text_image()
    with pytest.raises(UploadError):
        check_upload(png[:200], "scan.png", settings)


def test_extension_content_mismatch_rejected(settings):
    with pytest.raises(UploadError, match="content is image/png"):
        check_upload(make_text_image(), "scan.pdf", settings)


def test_size_and_page_limits(settings):
    small = replace(settings, max_upload_mb=0)
    with pytest.raises(UploadError, match="limit is 0 MB"):
        check_upload(make_text_pdf(), "a.pdf", small)
    with pytest.raises(UploadError, match="6 pages; the limit is 5"):
        check_upload(make_text_pdf(pages=6), "a.pdf", settings)
    assert check_upload(make_text_pdf(pages=5), "a.pdf", settings).page_count == 5


def test_upload_stored_under_generated_id_not_filename(settings):
    data = make_text_pdf()
    checked = check_upload(data, "../../etc/passwd.pdf", settings)
    doc = store_upload(data, "../../etc/passwd.pdf", checked, settings)
    path = Path(doc.stored_path)
    assert path.parent == settings.uploads_dir
    assert path.name == f"{doc.id}.pdf" and "passwd" not in path.name
    assert doc.original_filename == "passwd.pdf"
    assert path.read_bytes() == data


def test_exact_duplicate_upload_reuses_document(store, settings):
    data = make_text_pdf()
    first = ingest_bytes(store, settings, data, "a.pdf")
    second = ingest_bytes(store, settings, data, "renamed.pdf")
    assert not first.duplicate_of_existing and second.duplicate_of_existing
    assert second.document.id == first.document.id
    assert len(store.list_documents()) == 1


# ---------------------------------------------------------------- text / OCR fallback
def fake_ocr(text="Acme Widgets Ltd\nInvoice No: INV-1001\nTotal USD 2,360.00"):
    calls = []

    def ocr(img):
        calls.append(img.size)
        return OCRResult(text=text, confidence=91.0)

    return ocr, calls


def test_digital_pdf_uses_embedded_text_without_ocr(settings, tmp_path):
    p = tmp_path / "d.pdf"
    p.write_bytes(make_text_pdf(pages=2))
    ocr, calls = fake_ocr()
    pages = read_document_text(p, "application/pdf", settings, ocr=ocr)
    assert [pg.method for pg in pages] == ["embedded", "embedded"]
    assert [pg.page_number for pg in pages] == [1, 2]
    assert "INV-1001" in pages[0].text
    assert calls == []


def test_scanned_pdf_page_falls_back_to_ocr(settings, tmp_path):
    p = tmp_path / "s.pdf"
    p.write_bytes(make_image_only_pdf())
    ocr, calls = fake_ocr()
    pages = read_document_text(p, "application/pdf", settings, ocr=ocr)
    assert pages[0].method == "ocr" and pages[0].ocr_confidence == 91.0
    assert len(calls) == 1
    assert "INV-1001" in pages[0].text


def test_images_are_ocrd(settings, tmp_path):
    p = tmp_path / "s.jpg"
    p.write_bytes(make_text_image(fmt="JPEG"))
    ocr, calls = fake_ocr()
    pages = read_document_text(p, "image/jpeg", settings, ocr=ocr)
    assert pages[0].method == "ocr" and len(calls) == 1


def test_ocr_unavailable_goes_to_manual_review_without_calling_llm(store, settings):
    def no_tesseract(img):
        raise OCRUnavailable("Tesseract is not installed")

    res = ingest_bytes(store, settings, make_image_only_pdf(), "scan.pdf")
    provider = FakeProvider(good_payload())
    status = process_document(store, settings, res.document.id, provider=provider, ocr=no_tesseract)
    assert status.value == "review_required"
    assert provider.calls == 0  # nothing sent to the model
    state = load_state(store, res.document.id)
    assert state.ai_values is None
    assert {"insufficient_text", "ocr_quality"} <= {w.code for w in state.warnings}
    assert state.current_values.total is None


@pytest.mark.skipif(not HAS_TESSERACT, reason="tesseract binary not installed")
def test_real_tesseract_reads_scanned_pdf(settings, tmp_path):
    p = tmp_path / "s.pdf"
    p.write_bytes(make_image_only_pdf())
    pages = read_document_text(p, "application/pdf", settings)
    assert pages[0].method == "ocr"
    assert "INV-1001" in pages[0].text.replace(" ", "")
    assert "2,360.00" in pages[0].text


@pytest.mark.skipif(not HAS_TESSERACT, reason="tesseract binary not installed")
def test_real_sample_scans_end_to_end(store, settings):
    """The shipped scanned JPEG and image-only PDF produce the right amounts via OCR."""
    root = Path(__file__).resolve().parent.parent / "data" / "samples"
    for name, total in (("inv_008.jpg", "1126.13"), ("inv_009.pdf", "830.50")):
        res = ingest_bytes(store, settings, (root / name).read_bytes(), name)
        process_document(store, settings, res.document.id)
        assert store.get_pages(res.document.id)[0].method == "ocr"
        assert str(load_state(store, res.document.id).ai_values.total) == total
