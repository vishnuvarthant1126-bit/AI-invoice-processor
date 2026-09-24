"""Careful, deterministic parsing of raw strings into typed values.

Nothing here guesses: an ambiguous amount (``"1.234"``) or date (``"03/04/2025"``) is
reported as a problem and left as ``None`` so a reviewer decides.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .models import AMOUNT_FIELDS, FIELD_NAMES, InvoiceValues, RawExtraction, ValidationWarning


class ParseError(ValueError):
    pass


_CURRENCY_TOKENS = re.compile(
    r"(?i)\b(?:[A-Z]{3})\b|[€£₹¥$]|US\$|S\$|A\$|C\$|NZ\$|HK\$|RM|Rs\.?"
)
CURRENCY_SYMBOLS = {"€": "EUR", "£": "GBP", "₹": "INR"}


def parse_amount(raw: str | None) -> Decimal | None:
    """Parse a money string into Decimal. Raises ParseError when unsure."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    negative = False
    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1]
    s = _CURRENCY_TOKENS.sub("", s)
    s = s.replace(" ", "").replace(" ", "").replace("'", "").replace("’", "")
    if s.startswith("-") or s.startswith("−"):
        negative, s = True, s[1:]
    elif s.endswith("-"):
        negative, s = True, s[:-1]
    if not s or not re.fullmatch(r"[0-9.,]+", s) or not re.search(r"\d", s):
        raise ParseError(f"not a number: {raw!r}")

    has_dot, has_comma = "." in s, "," in s
    if has_dot and has_comma:
        dec_sep = "." if s.rfind(".") > s.rfind(",") else ","
        thou_sep = "," if dec_sep == "." else "."
        s = s.replace(thou_sep, "").replace(dec_sep, ".")
    elif has_comma or has_dot:
        sep = "," if has_comma else "."
        parts = s.split(sep)
        if len(parts) > 2:
            # repeated separator => thousands grouping (1,234,567 or 1.234.567 or 1,23,456)
            if not all(len(p) in (2, 3) for p in parts[1:]) or len(parts[-1]) != 3:
                raise ParseError(f"unrecognised grouping: {raw!r}")
            s = "".join(parts)
        else:
            head, tail = parts
            if len(tail) == 3 and head not in ("", "0"):
                if sep == ",":
                    # "2,000" - money is almost never written with 3 decimals; thousands.
                    s = head + tail
                else:
                    # "2.000" is 2000 in much of Europe but 2.0 elsewhere: let a human decide.
                    raise ParseError(f"ambiguous separator in {raw!r} (thousands or decimal?)")
            else:
                s = f"{head or '0'}.{tail}"
    try:
        value = Decimal(s)
    except InvalidOperation as exc:  # pragma: no cover - regex above makes this unlikely
        raise ParseError(f"not a number: {raw!r}") from exc
    return -value if negative else value


_UNAMBIGUOUS_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%d %B %Y",
    "%d %b %Y",
    "%B %d, %Y",
    "%b %d, %Y",
    "%B %d %Y",
    "%b %d %Y",
    "%d-%b-%Y",
    "%d-%B-%Y",
    "%d %b, %Y",
)


def parse_date(raw: str | None) -> date | None:
    """Parse a date string. Raises ParseError for unparseable or ambiguous dates."""
    if raw is None:
        return None
    s = re.sub(r"\s+", " ", str(raw).strip().rstrip("."))
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s, flags=re.I)
    if not s:
        return None
    for fmt in _UNAMBIGUOUS_DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    m = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})", s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        candidates = set()
        for d_, m_ in ((a, b), (b, a)):
            try:
                candidates.add(date(y, m_, d_))
            except ValueError:
                pass
        if len(candidates) == 1:
            return candidates.pop()
        if len(candidates) > 1:
            raise ParseError(f"ambiguous day/month order in {raw!r}")
    raise ParseError(f"unrecognised date: {raw!r}")


def normalize_currency(raw: str | None) -> str | None:
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    if s in CURRENCY_SYMBOLS:
        return CURRENCY_SYMBOLS[s]
    return s.upper()


def normalize_text(raw: str | None, max_len: int = 200) -> str | None:
    if raw is None:
        return None
    s = re.sub(r"\s+", " ", str(raw)).strip()
    return s[:max_len] or None


def parse_values(strings: dict[str, str | None]) -> tuple[InvoiceValues, list[ValidationWarning]]:
    """Parse field strings (from the model or from a reviewer form) into InvoiceValues.

    Fields that cannot be parsed become None plus an *error* warning that quotes the
    original text, so nothing unparseable is silently dropped or invented.
    """
    warnings: list[ValidationWarning] = []
    out: dict[str, object] = {}
    for name in FIELD_NAMES:
        raw = strings.get(name)
        raw = None if raw is None or str(raw).strip() == "" else str(raw)
        try:
            if name in AMOUNT_FIELDS:
                out[name] = parse_amount(raw)
            elif name == "invoice_date":
                out[name] = parse_date(raw)
            elif name == "currency":
                out[name] = normalize_currency(raw)
            else:
                out[name] = normalize_text(raw)
        except ParseError as exc:
            out[name] = None
            code = "invalid_date" if name == "invoice_date" else "unparseable_amount"
            warnings.append(
                ValidationWarning(
                    code=code,
                    field=name,
                    severity="error",
                    message=f"Could not read {name.replace('_', ' ')} from {raw!r}: {exc}. "
                    "Enter the value manually.",
                )
            )
    return InvoiceValues(**out), warnings


def normalize_extraction(raw: RawExtraction) -> tuple[InvoiceValues, list[ValidationWarning]]:
    return parse_values({name: getattr(raw, name).value for name in FIELD_NAMES})
