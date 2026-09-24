"""Deterministic checks. No AI output is trusted without passing through here.

Severity policy (see models.ValidationWarning):
  error   -> approval is blocked until the value is corrected (or the document is rejected)
  warning -> reviewer must tick "I have checked these warnings" to approve
  info    -> informational
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Callable, Iterable

from .models import AMOUNT_FIELDS, FIELD_NAMES, REQUIRED_FIELDS, Evidence, InvoiceValues, ValidationWarning

# Words indicating charges/credits that the v1 model (subtotal + tax = total) does not capture.
ADJUSTMENT_WORDS = re.compile(
    r"(?i)\b(discount|shipping|freight|delivery charge|delivery fee|handling|postage|rounding|"
    r"round[- ]off|deposit|amount paid|less paid|advance|credit applied|surcharge|service charge|tip)\b"
)
CURRENCY_MARKERS = re.compile(r"\b(USD|EUR|GBP|INR|SGD|AUD|CAD|NZD|JPY|CNY|HKD|CHF|MYR)\b|[€£₹]")
EARLIEST_PLAUSIBLE = date(2000, 1, 1)

MONEY = re.compile(r"\d(?![\d.,]*\s*%)")  # a number after the keyword that is not a percentage


def find_adjustments(document_text: str) -> list[str]:
    """Charge/credit lines the v1 model doesn't capture: keyword AND an amount on the same line.

    Requiring an amount avoids false positives such as a vendor called "Harbor Freight Logistics".
    """
    found = set()
    for line in (document_text or "").splitlines():
        for m in ADJUSTMENT_WORDS.finditer(line):
            if MONEY.search(line[m.end():]):
                found.add(m.group(1).lower())
    return sorted(found)


DuplicateLookup = Callable[[str, str], list[str]]  # (vendor, invoice_number) -> matching doc ids


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().casefold()


def check_required(values: InvoiceValues) -> list[ValidationWarning]:
    out = []
    for name in REQUIRED_FIELDS:
        if getattr(values, name) is None:
            out.append(ValidationWarning(
                code="missing_field", field=name, severity="error",
                message=f"{name.replace('_', ' ').capitalize()} is missing. Enter it from the document or reject.",
            ))
    for name in ("subtotal", "tax"):
        if getattr(values, name) is None:
            out.append(ValidationWarning(
                code="missing_field", field=name, severity="warning",
                message=f"{name.capitalize()} is missing, so the total cannot be fully checked.",
            ))
    return out


def check_date(values: InvoiceValues, today: date | None = None) -> list[ValidationWarning]:
    d = values.invoice_date
    if d is None:
        return []
    today = today or date.today()
    if d < EARLIEST_PLAUSIBLE or d > today + timedelta(days=60):
        return [ValidationWarning(
            code="implausible_date", field="invoice_date", severity="error",
            message=f"Invoice date {d.isoformat()} is implausible (before 2000 or more than 60 days in the future).",
        )]
    if d > today:
        return [ValidationWarning(
            code="future_date", field="invoice_date", severity="warning",
            message=f"Invoice date {d.isoformat()} is in the future.",
        )]
    return []


def check_amounts(values: InvoiceValues) -> list[ValidationWarning]:
    out = []
    for name in AMOUNT_FIELDS:
        v = getattr(values, name)
        if v is not None and v < 0:
            out.append(ValidationWarning(
                code="negative_amount", field=name, severity="error",
                message=f"{name.capitalize()} is negative ({v}). Credit notes are out of scope for v1.",
            ))
    return out


def check_currency(values: InvoiceValues, supported: Iterable[str]) -> list[ValidationWarning]:
    c = values.currency
    if c is None:
        return []
    if not re.fullmatch(r"[A-Z]{3}", c) or c not in set(supported):
        return [ValidationWarning(
            code="unsupported_currency", field="currency", severity="error",
            message=f"Currency '{c}' is not a supported ISO 4217 code.",
        )]
    return []


def check_arithmetic(
    values: InvoiceValues, document_text: str = "", tolerance: Decimal = Decimal("0.02")
) -> list[ValidationWarning]:
    sub, tax, total = values.subtotal, values.tax, values.total
    adjustments = find_adjustments(document_text)
    out: list[ValidationWarning] = []
    symbol_codes = {"€": "EUR", "£": "GBP", "₹": "INR"}
    mentioned = {symbol_codes.get(m.group(0), m.group(0)) for m in CURRENCY_MARKERS.finditer(document_text or "")}
    if len(mentioned) > 1:
        out.append(ValidationWarning(
            code="multiple_currencies", field="currency", severity="warning",
            message="The document mentions more than one currency. Amounts must all be in the invoice "
                    "currency; they are never converted or added across currencies.",
        ))
    if sub is None or total is None or tax is None:
        if total is not None and (sub is not None or tax is not None):
            out.append(ValidationWarning(
                code="arithmetic_unchecked", field="total", severity="info",
                message="Subtotal + tax = total could not be checked because a value is missing.",
            ))
        return out
    diff = sub + tax - total
    if abs(diff) <= tolerance:
        return out
    if adjustments:
        out.append(ValidationWarning(
            code="total_unresolved", field="total", severity="warning",
            message=(f"Subtotal {sub} + tax {tax} = {sub + tax}, but total is {total} (off by {abs(diff)}). "
                     f"The document mentions {', '.join(adjustments)}, which v1 does not model - "
                     "confirm the total against the document."),
        ))
    else:
        out.append(ValidationWarning(
            code="arithmetic_mismatch", field="total", severity="error",
            message=(f"Subtotal {sub} + tax {tax} = {sub + tax}, but total is {total} "
                     f"(off by {abs(diff)}, tolerance {tolerance}). Correct the misread value, or reject "
                     "the invoice if the document itself is inconsistent."),
        ))
    return out


def check_duplicate(values: InvoiceValues, lookup: DuplicateLookup | None) -> list[ValidationWarning]:
    if lookup is None or not values.vendor or not values.invoice_number:
        return []
    matches = lookup(values.vendor, values.invoice_number)
    if not matches:
        return []
    return [ValidationWarning(
        code="duplicate_invoice", field="invoice_number", severity="error",
        message=(f"An approved invoice from '{values.vendor}' with number '{values.invoice_number}' already "
                 f"exists (document {', '.join(m[:8] for m in matches)}). It will not be overwritten; "
                 "reject this one or correct the number."),
    )]


def check_evidence(
    values: InvoiceValues,
    evidence: dict[str, Evidence],
    page_texts: dict[int, str],
    fields: Iterable[str] = FIELD_NAMES,
) -> list[ValidationWarning]:
    """Flag AI values that have no evidence, or whose evidence is not in the document text."""
    out = []
    all_text = _norm_ws(" ".join(page_texts.values()))
    for name in fields:
        if getattr(values, name) is None:
            continue
        ev = evidence.get(name)
        if ev is None or not ev.text.strip():
            out.append(ValidationWarning(
                code="unverified_value", field=name, severity="warning",
                message="No source evidence was returned for this value; check it against the document.",
            ))
            continue
        haystack = _norm_ws(page_texts.get(ev.page, "")) if ev.page in page_texts else all_text
        if _norm_ws(ev.text) not in haystack and _norm_ws(ev.text) not in all_text:
            out.append(ValidationWarning(
                code="evidence_not_found", field=name, severity="warning",
                message=f"The quoted evidence \"{ev.text[:80]}\" was not found in the document text.",
            ))
    return out


def validate_values(
    values: InvoiceValues,
    *,
    page_texts: dict[int, str] | None = None,
    evidence: dict[str, Evidence] | None = None,
    evidence_fields: Iterable[str] | None = None,
    duplicate_lookup: DuplicateLookup | None = None,
    supported_currencies: Iterable[str] = (),
    tolerance: Decimal = Decimal("0.02"),
    today: date | None = None,
) -> list[ValidationWarning]:
    """Run all rules. ``evidence_fields`` limits evidence checks to AI-sourced (unchanged) fields."""
    page_texts = page_texts or {}
    doc_text = "\n".join(page_texts.values())
    warnings: list[ValidationWarning] = []
    warnings += check_required(values)
    warnings += check_date(values, today)
    warnings += check_amounts(values)
    warnings += check_currency(values, supported_currencies)
    warnings += check_arithmetic(values, doc_text, tolerance)
    warnings += check_duplicate(values, duplicate_lookup)
    if evidence is not None:
        warnings += check_evidence(values, evidence, page_texts,
                                   FIELD_NAMES if evidence_fields is None else evidence_fields)
    return warnings


def blocking(warnings: Iterable[ValidationWarning]) -> list[ValidationWarning]:
    return [w for w in warnings if w.severity == "error"]


def needs_ack(warnings: Iterable[ValidationWarning]) -> list[ValidationWarning]:
    return [w for w in warnings if w.severity == "warning"]
