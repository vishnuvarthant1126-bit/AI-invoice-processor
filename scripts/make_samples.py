"""Generate the synthetic sample invoices and the ground-truth answer key.

All vendors, people and numbers are fictional. Run from the project root:

    python scripts/make_samples.py

Outputs data/samples/*.pdf|png|jpg, data/samples/bad/*, and data/ground_truth.csv.
The answer key is written from the same spec that draws each invoice, then checked by
viewing every rendered file (see README "Ground truth"). Re-verify it by eye if you edit specs.
"""
from __future__ import annotations

import csv
import io
import random
import sys
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import pymupdf as fitz  # PyMuPDF
from PIL import Image, ImageFilter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "data" / "samples"
D = Decimal


@dataclass
class Spec:
    sample_id: str
    kind: str  # pdf | png | jpg | scanpdf
    split: str  # dev | holdout
    vendor: str
    vendor_lines: list[str]
    bill_to: list[str]
    invoice_number: str | None
    date_display: str | None
    date_iso: str | None
    currency_code: str | None  # ground truth (None if not stated on the document)
    currency_label: str  # what is printed next to amounts
    items: list[tuple[str, int, Decimal]]
    tax_label: str
    tax: Decimal
    total_printed: Decimal
    extras: list[tuple[str, Decimal]] = field(default_factory=list)  # printed after subtotal
    number_style: str = "en"  # en | eu
    layout: str = "classic"  # classic | modern | minimal
    two_pages: bool = False
    title: str = "INVOICE"
    notes: str = ""
    header_line: str | None = None

    @property
    def subtotal(self) -> Decimal:
        return sum((q * p for _, q, p in self.items), D("0"))


def money(v: Decimal, style: str) -> str:
    s = f"{v:,.2f}"
    if style == "eu":
        s = s.replace(",", "X").replace(".", ",").replace("X", ".")
    return s


SPECS: list[Spec] = [
    Spec("inv_001", "pdf", "dev", "Kaveri Office Supplies Pvt Ltd",
         ["Kaveri Office Supplies Pvt Ltd", "14 Anna Salai, Chennai 600002", "GSTIN 33AAAAA0000A1Z5"],
         ["Bill To:", "Marina Robotics Lab", "Guindy, Chennai"],
         "KOS/2026/0412", "12 March 2026", "2026-03-12", "INR", "INR",
         [("A4 paper ream (500 sheets)", 40, D("30.00")), ("Printer toner cartridge", 4, D("200.00"))],
         "GST @ 18%", D("360.00"), D("2360.00"), title="TAX INVOICE",
         notes="Clean digital PDF; mirrors the build-guide example (2000 + 360 = 2360)."),
    Spec("inv_002", "pdf", "dev", "Rheinwerk Messtechnik GmbH",
         ["Rheinwerk Messtechnik GmbH", "Industriestrasse 12, 50667 Koeln", "USt-IdNr. DE123456789"],
         ["Rechnungsempfaenger / Bill To:", "Nordlicht Automation AG", "Hamburg"],
         "RW-26-00873", "2026-04-03", "2026-04-03", "EUR", "EUR",
         [("Laser distance sensor LD-40", 6, D("412.50")), ("Calibration service", 1, D("780.00"))],
         "VAT 19%", D("618.45"), D("3873.45"), number_style="eu", layout="modern",
         notes="European number format (1.234,56)."),
    Spec("inv_003", "pdf", "holdout", "Thornbury Print & Design Ltd",
         ["Thornbury Print & Design Ltd", "22 Mill Lane, Bristol BS1 4XY", "VAT Reg GB 987 6543 21"],
         ["Bill To:", "Harbourside Events", "Bristol"],
         "TPD-5531", "7 May 2026", "2026-05-07", "GBP", "GBP",
         [(f"Event banner design, variant {i}", 1, D("85.00")) for i in range(1, 25)],
         "VAT 20%", D("408.00"), D("2448.00"), two_pages=True,
         notes="Two-page invoice: line items on page 1, totals on page 2."),
    Spec("inv_004", "pdf", "dev", "Bluepeak Cloud Services LLC",
         ["Bluepeak Cloud Services LLC", "500 Market St, Denver CO 80202"],
         ["Bill To:", "Summit Analytics Inc", "Boulder CO"],
         "BP-100245", "May 20, 2026", "2026-05-20", "USD", "USD",
         [("Managed database, May", 1, D("1500.00")), ("Support hours", 5, D("100.00"))],
         "Sales Tax 18%", D("360.00"), D("2860.00"),
         notes="INTENTIONALLY INCONSISTENT: 2000 + 360 = 2360 but printed total is 2860."),
    Spec("inv_005", "pdf", "dev", "Greenleaf Catering Co.",
         ["Greenleaf Catering Co.", "8 Orchard Road, Singapore 238823"],
         ["Bill To:", "Temasek Design Studio", "Singapore"],
         None, "2 June 2026", "2026-06-02", "SGD", "SGD",
         [("Lunch buffet (30 pax)", 30, D("18.00")), ("Beverage package", 1, D("60.00"))],
         "GST 9%", D("54.00"), D("654.00"), layout="minimal",
         notes="Invoice number intentionally missing."),
    Spec("inv_006", "pdf", "dev", "Outback Gear Supplies Pty Ltd",
         ["Outback Gear Supplies Pty Ltd", "40 George St, Sydney NSW 2000", "ABN 12 345 678 901"],
         ["Bill To:", "Coastal Survey Team", "Newcastle NSW"],
         "OGS-7781", "15 June 2026", "2026-06-15", "AUD", "AUD",
         [("Field backpack", 10, D("120.00")), ("Rain shell", 10, D("30.00"))],
         "GST 8%", D("108.00"), D("1503.00"),
         extras=[("Discount (10%)", D("-150.00")), ("Shipping", D("45.00"))],
         notes="Discount and shipping: subtotal + tax != total by design (unresolved-total case)."),
    Spec("inv_007", "png", "dev", "Lion City Electronics Pte Ltd",
         ["Lion City Electronics Pte Ltd", "3 Kallang Way, Singapore 349057", "GST Reg M2-0012345-6"],
         ["Bill To:", "SUTD Robotics Studio", "8 Somapah Road, Singapore"],
         "LCE-230981", "21 July 2026", "2026-07-21", "SGD", "SGD",
         [("Servo motor MG996R", 12, D("14.50")), ("LiPo battery 3S 2200mAh", 4, D("38.00"))],
         "GST 9%", D("29.34"), D("355.34"),
         notes="Scanned PNG (slight skew + noise)."),
    Spec("inv_008", "jpg", "holdout", "Harbor Freight Logistics Inc",
         ["Harbor Freight Logistics Inc", "1200 Pier Ave, Oakland CA 94607"],
         ["Bill To:", "Bayview Hardware", "San Jose CA"],
         "HFL-44120", "August 4, 2026", "2026-08-04", "USD", "USD",
         [("Container drayage", 2, D("450.00")), ("Pallet storage (week)", 6, D("25.00"))],
         "Sales Tax 7.25%", D("76.13"), D("1126.13"), layout="modern",
         notes="Photo-like JPEG: rotated ~1.5 deg, blur, JPEG artefacts."),
    Spec("inv_009", "scanpdf", "dev", "Southern Cross Printing Pty Ltd",
         ["Southern Cross Printing Pty Ltd", "9 Collins St, Melbourne VIC 3000"],
         ["Bill To:", "Yarra Valley Wines", "Healesville VIC"],
         "SCP-2026-118", "30 July 2026", "2026-07-30", "AUD", "AUD",
         [("Wine labels (1000)", 3, D("220.00")), ("Die-cut setup", 1, D("95.00"))],
         "GST 10%", D("75.50"), D("830.50"),
         notes="Image-only (scanned) PDF: no embedded text, needs OCR fallback."),
    Spec("inv_010", "pdf", "holdout", "Maple Ridge Consulting",
         ["Maple Ridge Consulting", "77 Elm Street, Portland OR 97201"],
         ["Bill To:", "Cascade Nonprofit Trust", "Portland OR"],
         "MRC-0091", "2026-08-18", "2026-08-18", None, "$",
         [("Strategy workshop", 1, D("1200.00")), ("Follow-up report", 1, D("450.00"))],
         "Tax (exempt)", D("0.00"), D("1650.00"), layout="minimal",
         notes="Zero-tax invoice; amounts shown only with a bare '$', so currency is NOT stated (null)."),
    Spec("inv_011", "png", "holdout", "Sakura Office Furniture K.K. Ltd",
         ["Sakura Office Furniture K.K. Ltd", "2-1 Marunouchi, Tokyo"],
         ["Bill To:", "Pacific Robotics Pte Ltd", "Singapore"],
         "SOF-88213", None, None, "USD", "USD",
         [("Ergonomic chair", 5, D("310.00")), ("Standing desk", 2, D("540.00"))],
         "Tax 8%", D("210.40"), D("2830.40"),
         notes="Scanned PNG; invoice date missing; INTENTIONALLY INCONSISTENT total (2630 + 210.40 = 2840.40, printed 2830.40)."),
    Spec("inv_012", "pdf", "holdout", "@Home Supplies Ltd",
         ["@Home Supplies Ltd", "250 King St W, Toronto ON M5V 1J5", "HST # 123456789 RT0001"],
         ["Bill To:", "Lakeshore Robotics Club", "Toronto ON"],
         "=SUM(A1)-7", "Sep 1, 2026", "2026-09-01", "CAD", "CAD",
         [("Storage bins", 20, D("12.50")), ("Label printer", 1, D("149.00"))],
         "HST 13%", D("51.87"), D("450.87"), layout="modern",
         notes="Vendor starts with '@' and invoice number with '=' to test CSV formula escaping."),
]


def draw_pdf(spec: Spec) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    ns = spec.number_style
    cur = spec.currency_label

    def header():
        y = H - 60
        if spec.layout == "modern":
            c.setFillGray(0.15)
            c.rect(0, H - 110, W, 110, stroke=0, fill=1)
            c.setFillGray(1)
            c.setFont("Helvetica-Bold", 20)
            c.drawString(40, H - 55, spec.vendor_lines[0])
            c.setFont("Helvetica", 9)
            for i, line in enumerate(spec.vendor_lines[1:]):
                c.drawString(40, H - 72 - 12 * i, line)
            c.setFont("Helvetica-Bold", 24)
            c.drawRightString(W - 40, H - 55, spec.title)
            c.setFillGray(0)
            y = H - 140
        else:
            c.setFont("Helvetica-Bold", 16 if spec.layout == "classic" else 13)
            c.drawString(40, y, spec.vendor_lines[0])
            c.setFont("Helvetica", 9)
            for i, line in enumerate(spec.vendor_lines[1:]):
                c.drawString(40, y - 14 - 12 * i, line)
            c.setFont("Helvetica-Bold", 22)
            c.drawRightString(W - 40, y, spec.title)
            y -= 70
        c.setFont("Helvetica", 10)
        meta = []
        if spec.invoice_number:
            meta.append(("Invoice No:", spec.invoice_number))
        if spec.date_display:
            meta.append(("Invoice Date:", spec.date_display))
        meta.append(("Due:", "Net 30"))
        for i, (k, v) in enumerate(meta):
            c.drawRightString(W - 150, y - 14 * i, k)
            c.drawString(W - 145, y - 14 * i, v)
        for i, line in enumerate(spec.bill_to):
            c.setFont("Helvetica-Bold" if i == 0 else "Helvetica", 10)
            c.drawString(40, y - 14 * i, line)
        return y - 14 * max(len(meta), len(spec.bill_to)) - 25

    def items_table(y, rows):
        c.setFont("Helvetica-Bold", 10)
        c.drawString(40, y, "Description")
        c.drawRightString(360, y, "Qty")
        c.drawRightString(450, y, f"Unit ({cur})")
        c.drawRightString(W - 40, y, f"Amount ({cur})")
        c.line(40, y - 4, W - 40, y - 4)
        c.setFont("Helvetica", 10)
        y -= 18
        for desc, q, p in rows:
            c.drawString(40, y, desc)
            c.drawRightString(360, y, str(q))
            c.drawRightString(450, y, money(p, ns))
            c.drawRightString(W - 40, y, money(q * p, ns))
            y -= 16
        return y

    def totals(y):
        c.line(330, y + 6, W - 40, y + 6)
        lines = [("Subtotal", spec.subtotal)] + spec.extras + [(spec.tax_label, spec.tax)]
        c.setFont("Helvetica", 10)
        for k, v in lines:
            c.drawString(340, y - 8, k)
            c.drawRightString(W - 40, y - 8, f"{cur} {money(v, ns)}" if cur != "$" else f"${money(v, ns)}")
            y -= 16
        c.setFont("Helvetica-Bold", 12)
        label = "Amount Due" if spec.layout == "modern" else "Total"
        c.drawString(340, y - 12, label)
        c.drawRightString(W - 40, y - 12,
                          f"{cur} {money(spec.total_printed, ns)}" if cur != "$" else f"${money(spec.total_printed, ns)}")
        c.setFont("Helvetica-Oblique", 8)
        c.drawString(40, 50, "Payment by bank transfer within 30 days. Thank you for your business.")

    y = header()
    if spec.two_pages:
        items_table(y, spec.items)
        c.setFont("Helvetica", 8)
        c.drawRightString(W - 40, 30, "Page 1 of 2")
        c.showPage()
        c.setFont("Helvetica-Bold", 12)
        c.drawString(40, H - 60, f"{spec.vendor} - Invoice {spec.invoice_number} (continued)")
        totals(H - 110)
        c.setFont("Helvetica", 8)
        c.drawRightString(W - 40, 30, "Page 2 of 2")
    else:
        y = items_table(y, spec.items)
        totals(y - 10)
    c.showPage()
    c.save()
    return buf.getvalue()


def scanify(img: Image.Image, angle: float, blur: float, noise: int, seed: int) -> Image.Image:
    rnd = random.Random(seed)
    img = img.convert("L").rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=255)
    img = img.filter(ImageFilter.GaussianBlur(blur))
    px = img.load()
    for _ in range(img.width * img.height // 60):
        x, y = rnd.randrange(img.width), rnd.randrange(img.height)
        px[x, y] = max(0, min(255, px[x, y] + rnd.randint(-noise, noise)))
    return img


def page_image(pdf_bytes: bytes, dpi: int) -> Image.Image:
    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        pix = doc.load_page(0).get_pixmap(dpi=dpi)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def build(spec: Spec) -> str:
    pdf = draw_pdf(spec)
    if spec.kind == "pdf":
        name = f"{spec.sample_id}.pdf"
        (SAMPLES / name).write_bytes(pdf)
    elif spec.kind == "png":
        name = f"{spec.sample_id}.png"
        scanify(page_image(pdf, 200), angle=0.6, blur=0.6, noise=60, seed=7).save(SAMPLES / name)
    elif spec.kind == "jpg":
        name = f"{spec.sample_id}.jpg"
        img = scanify(page_image(pdf, 170), angle=-1.5, blur=0.9, noise=70, seed=11)
        img.save(SAMPLES / name, quality=55)
    elif spec.kind == "scanpdf":
        name = f"{spec.sample_id}.pdf"
        img = scanify(page_image(pdf, 200), angle=0.4, blur=0.5, noise=50, seed=3)
        b = io.BytesIO()
        img.convert("RGB").save(b, format="PDF", resolution=200)  # image-only PDF, no text layer
        (SAMPLES / name).write_bytes(b.getvalue())
    else:
        raise ValueError(spec.kind)
    return name


def main() -> int:
    SAMPLES.mkdir(parents=True, exist_ok=True)
    (SAMPLES / "bad").mkdir(exist_ok=True)
    rows = []
    for spec in SPECS:
        name = build(spec)
        rows.append({
            "sample_id": spec.sample_id, "filename": name, "split": spec.split,
            "vendor": spec.vendor, "invoice_number": spec.invoice_number or "",
            "invoice_date": spec.date_iso or "", "currency": spec.currency_code or "",
            "subtotal": f"{spec.subtotal:.2f}", "tax": f"{spec.tax:.2f}", "total": f"{spec.total_printed:.2f}",
            "verified_by": "", "notes": spec.notes,
        })
    # Broken / unsupported files for upload-check demos (not part of the answer key)
    (SAMPLES / "bad" / "truncated_invoice.pdf").write_bytes(draw_pdf(SPECS[0])[:600])
    (SAMPLES / "bad" / "not_really_a.png").write_bytes(b"this is plain text pretending to be an image")
    (SAMPLES / "bad" / "empty.jpg").write_bytes(b"")

    gt = ROOT / "data" / "ground_truth.csv"
    existing = {}
    if gt.exists():  # keep any human verification already recorded
        with gt.open(newline="", encoding="utf-8") as f:
            existing = {r["sample_id"]: r.get("verified_by", "") for r in csv.DictReader(f)}
    for r in rows:
        r["verified_by"] = existing.get(r["sample_id"], "")
    with gt.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {len(rows)} samples to {SAMPLES} and answer key to {gt}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
