from datetime import date
from decimal import Decimal

import pytest

from src.models import RawExtraction
from src.normalize import ParseError, normalize_extraction, parse_amount, parse_date


@pytest.mark.parametrize("raw,expected", [
    ("2360.00", Decimal("2360.00")),
    ("2,360.00", Decimal("2360.00")),
    ("USD 1,126.13", Decimal("1126.13")),
    ("$1,650.00", Decimal("1650.00")),
    ("3.873,45", Decimal("3873.45")),          # European
    ("1.234.567,89", Decimal("1234567.89")),
    ("1,23,456.50", Decimal("123456.50")),     # Indian grouping
    ("2,000", Decimal("2000")),
    ("12,5", Decimal("12.5")),
    ("(150.00)", Decimal("-150.00")),
    ("-150.00", Decimal("-150.00")),
    ("0.00", Decimal("0.00")),
    ("€ 99,90", Decimal("99.90")),
    (None, None),
])
def test_parse_amount(raw, expected):
    assert parse_amount(raw) == expected


def test_amounts_are_exact_decimals_not_floats():
    assert parse_amount("0.10") + parse_amount("0.20") == Decimal("0.30")


@pytest.mark.parametrize("raw", ["2.000", "abc", "12..", "1,2,3"])
def test_parse_amount_refuses_to_guess(raw):
    with pytest.raises(ParseError):
        parse_amount(raw)


@pytest.mark.parametrize("raw,expected", [
    ("2026-03-12", date(2026, 3, 12)),
    ("12 March 2026", date(2026, 3, 12)),
    ("March 12, 2026", date(2026, 3, 12)),
    ("12th Mar 2026", date(2026, 3, 12)),
    ("25/12/2026", date(2026, 12, 25)),  # only one valid reading
    ("15.03.2026", date(2026, 3, 15)),
])
def test_parse_date(raw, expected):
    assert parse_date(raw) == expected


@pytest.mark.parametrize("raw", ["03/04/2026", "31/02/2026", "next Tuesday", "2026-13-01"])
def test_parse_date_rejects_ambiguous_or_invalid(raw):
    with pytest.raises(ParseError):
        parse_date(raw)


def test_unparseable_model_values_become_null_with_error_warning():
    raw = RawExtraction.model_validate({
        "invoice_date": {"value": "03/04/2026", "evidence": "Date: 03/04/2026", "page": 1},
        "total": {"value": "about 2k", "evidence": "Total about 2k", "page": 1},
    })
    values, warnings = normalize_extraction(raw)
    assert values.invoice_date is None and values.total is None
    codes = {(w.code, w.field, w.severity) for w in warnings}
    assert ("invalid_date", "invoice_date", "error") in codes
    assert ("unparseable_amount", "total", "error") in codes
    # the original model text is preserved in the raw extraction
    assert raw.invoice_date.value == "03/04/2026"
