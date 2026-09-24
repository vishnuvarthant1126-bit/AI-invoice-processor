from datetime import date
from decimal import Decimal

from src.models import Evidence, InvoiceValues
from src.validate import blocking, validate_values

CURRENCIES = {"USD", "EUR", "INR"}
TODAY = date(2026, 9, 24)


def vals(**kw):
    base = dict(vendor="Acme Ltd", invoice_number="INV-1", invoice_date=date(2026, 3, 12), currency="USD",
                subtotal=Decimal("2000.00"), tax=Decimal("360.00"), total=Decimal("2360.00"))
    base.update(kw)
    return InvoiceValues(**base)


def codes(ws):
    return {(w.code, w.field, w.severity) for w in ws}


def check(v, text="", **kw):
    return validate_values(v, page_texts={1: text}, supported_currencies=CURRENCIES, today=TODAY, **kw)


def test_valid_invoice_has_no_warnings():
    assert check(vals()) == []


def test_rounding_within_tolerance_passes():
    assert check(vals(total=Decimal("2360.02"))) == []
    assert check(vals(total=Decimal("2359.98"))) == []


def test_arithmetic_mismatch_beyond_tolerance_is_blocking():
    ws = check(vals(total=Decimal("2360.03")))
    assert ("arithmetic_mismatch", "total", "error") in codes(ws)
    ws = check(vals(total=Decimal("2860.00")))
    msg = next(w.message for w in ws if w.code == "arithmetic_mismatch")
    assert "2360.00" in msg and "2860.00" in msg


def test_discount_or_shipping_gives_unresolved_warning_not_error():
    ws = check(vals(total=Decimal("2300.00")), text="Subtotal 2000\nDiscount (5%) -100\nShipping 40\nTotal 2300")
    assert ("total_unresolved", "total", "warning") in codes(ws)
    assert not blocking(ws)


def test_missing_required_fields_are_blocking_and_missing_tax_is_a_warning():
    ws = check(vals(vendor=None, invoice_number=None, invoice_date=None, currency=None, total=None, tax=None))
    c = codes(ws)
    for f in ("vendor", "invoice_number", "invoice_date", "currency", "total"):
        assert ("missing_field", f, "error") in c
    assert ("missing_field", "tax", "warning") in c


def test_zero_tax_is_valid():
    assert check(vals(tax=Decimal("0.00"), total=Decimal("2000.00"))) == []


def test_negative_amount_is_blocking():
    assert ("negative_amount", "tax", "error") in codes(check(vals(tax=Decimal("-1"), total=Decimal("1999"))))


def test_unsupported_currency_is_blocking():
    assert ("unsupported_currency", "currency", "error") in codes(check(vals(currency="XYZ")))
    assert ("unsupported_currency", "currency", "error") in codes(check(vals(currency="$")))


def test_implausible_and_future_dates():
    assert ("implausible_date", "invoice_date", "error") in codes(check(vals(invoice_date=date(1999, 1, 1))))
    assert ("implausible_date", "invoice_date", "error") in codes(check(vals(invoice_date=date(2027, 6, 1))))
    assert ("future_date", "invoice_date", "warning") in codes(check(vals(invoice_date=date(2026, 10, 1))))


def test_duplicate_vendor_and_number_is_flagged():
    seen = []

    def lookup(vendor, number):
        seen.append((vendor, number))
        return ["abcdef1234"]

    ws = check(vals(), duplicate_lookup=lookup)
    assert ("duplicate_invoice", "invoice_number", "error") in codes(ws)
    assert seen == [("Acme Ltd", "INV-1")]
    assert check(vals(), duplicate_lookup=lambda v, n: []) == []


def test_evidence_missing_or_not_in_text_is_flagged():
    text = "Acme Ltd\nInvoice No: INV-1\nTotal USD 2,360.00"
    ev = {"vendor": Evidence(text="Acme Ltd", page=1),
          "invoice_number": Evidence(text="Invoice No: INV-9", page=1)}  # not in the text
    ws = check(vals(), text=text, evidence=ev, evidence_fields=["vendor", "invoice_number", "total"])
    c = codes(ws)
    assert ("evidence_not_found", "invoice_number", "warning") in c
    assert ("unverified_value", "total", "warning") in c
    assert not any(w.field == "vendor" for w in ws)


def test_multiple_currencies_warning():
    ws = check(vals(), text="Total EUR 2,360.00 (approx USD 2,500)")
    assert ("multiple_currencies", "currency", "warning") in codes(ws)


def test_adjustment_word_without_amount_is_not_an_adjustment():
    # "Freight" in the vendor name must not excuse a real mismatch
    ws = check(vals(total=Decimal("2396.00")), text="Harbor Freight Logistics Inc\nTotal 2,396.00")
    assert ("arithmetic_mismatch", "total", "error") in codes(ws)
