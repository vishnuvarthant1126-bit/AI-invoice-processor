"""Offline, deterministic baseline extractor (NOT an LLM).

Lets the app, demo, tests and evaluation run with no API key or network. It uses simple
label-based regexes, returns the same JSON shape as the LLM providers, and goes through the
same Pydantic validation and deterministic checks. Expect it to be weaker than an LLM on
unfamiliar layouts; the evaluation report states which extractor produced the numbers.
"""
from __future__ import annotations

import json
import re

from .base import ProviderResponse

PAGE_MARK = re.compile(r"^=== Page (\d+) ===$")
AMOUNT = r"\(?-?(?:[A-Z]{3}\s?|US\$|S\$|A\$|[€£₹$])?\s?-?\d[\d.,']*\d\)?|(?<![\d.,])\d(?![\d.,])"
CURRENCY_CODES = ("USD EUR GBP INR SGD AUD CAD NZD JPY CNY HKD CHF SEK NOK DKK MYR IDR THB PHP "
                  "VND KRW AED SAR ZAR BRL MXN").split()
SKIP_VENDOR = re.compile(
    r"(?i)^(tax\s+)?invoice\b|^page\b|^bill\s*to|^ship\s*to|^date\b|^from\b:?$|^original\b|^copy\b|^receipt\b"
)


def _lines(document_text: str) -> list[tuple[int | None, str]]:
    out: list[tuple[int | None, str]] = []
    page: int | None = None
    for raw in document_text.splitlines():
        line = raw.strip()
        m = PAGE_MARK.match(line)
        if m:
            page = int(m.group(1))
            continue
        if line:
            out.append((page, re.sub(r"\s+", " ", line)))
    return out


def _field(value, evidence, page):
    return {"value": value, "evidence": evidence, "page": page}


def _empty():
    return _field(None, None, None)


def _find_label_value(lines, label_re: str, value_re: str, last: bool = False, amount: bool = False):
    """Find `label ... value` on one line, or label on one line and value on the next."""
    hits = []
    lab = re.compile(label_re, re.I)
    val = re.compile(value_re)
    for i, (page, line) in enumerate(lines):
        m = lab.search(line)
        if not m:
            continue
        rest = line[m.end():]
        if amount:
            rest = re.sub(r"\d+(?:[.,]\d+)?\s*%", " ", rest)  # ignore rates like "18%"
            found = list(val.finditer(rest))
            vm = found[-1] if found else None  # the amount is the last number on the line
        else:
            vm = val.search(rest)
        if vm:
            hits.append((vm.group(0).strip(" :#"), line, page))
        elif i + 1 < len(lines):
            nxt_page, nxt = lines[i + 1]
            vm = val.match(nxt)
            if vm:
                hits.append((vm.group(0).strip(" :#"), f"{line} {nxt}"[:120], nxt_page))
        if hits and not last:
            break
    if not hits:
        return _empty()
    value, evidence, page = hits[-1] if last else hits[0]
    return _field(value, evidence[:120], page)


def _amount_value(s: str) -> str:
    s = s.strip()
    s = re.sub(r"(?i)[A-Z]{3}|US\$|S\$|A\$|[€£₹$]", "", s).strip()
    return s


def extract_with_rules(document_text: str) -> dict:
    lines = _lines(document_text)
    result: dict[str, dict] = {}

    # vendor: explicit "From:" block, otherwise first plausible heading line
    vendor = _empty()
    for i, (page, line) in enumerate(lines):
        m = re.match(r"(?i)^(?:from|bill\s*from|seller|supplier|vendor)\s*:?\s*(.*)$", line)
        if m:
            name = m.group(1).strip()
            if not name and i + 1 < len(lines):
                name, page = lines[i + 1][1], lines[i + 1][0]
            if name:
                vendor = _field(name, line if m.group(1).strip() else f"{line} {name}", page)
                break
    if vendor["value"] is None:
        for page, line in lines[:8]:
            if SKIP_VENDOR.search(line) or not re.search(r"[A-Za-z]{3}", line):
                continue
            if SKIP_VENDOR.search(line) is None and re.search(
                    r"(?i)\b(ltd|llc|inc|gmbh|pte|pty|co|company|limited|corp|studio|supplies|services|"
                    r"traders|enterprises|solutions)\b", line):
                # PDF text sorting can put the page title on the same line as the vendor name
                name = re.sub(r"(?i)\s+(tax\s+)?invoice$", "", line).strip()
                vendor = _field(name, line, page)
                break
    result["vendor"] = vendor

    result["invoice_number"] = _find_label_value(
        lines,
        r"invoice\s*(?:no\.?|number|num|#|id)\s*[:#.]?\s*",
        r"^[A-Z0-9][A-Z0-9\-/_.]{1,30}",
    )
    if result["invoice_number"]["value"] and not re.search(r"\d", result["invoice_number"]["value"]):
        result["invoice_number"] = _empty()

    date_re = (r"\d{4}-\d{2}-\d{2}|\d{1,2}[./-]\d{1,2}[./-]\d{4}|\d{1,2}(?:st|nd|rd|th)? [A-Za-z]{3,9},? \d{4}"
               r"|[A-Za-z]{3,9} \d{1,2}(?:st|nd|rd|th)?,? \d{4}|\d{1,2}-[A-Za-z]{3}-\d{4}")
    result["invoice_date"] = _find_label_value(
        lines, r"(?:invoice\s*date|date\s*of\s*issue|issue\s*date|^date)\s*[:.]?\s*", date_re
    )

    # currency: explicit ISO code, else unambiguous symbol; a bare "$" stays null
    cur = _empty()
    for page, line in lines:
        m = re.search(r"\b(" + "|".join(CURRENCY_CODES) + r")\b", line)
        if m:
            cur = _field(m.group(1), line[:120], page)
            break
    if cur["value"] is None:
        for sym, code in (("€", "EUR"), ("£", "GBP"), ("₹", "INR"), ("S$", "SGD"), ("A$", "AUD"), ("US$", "USD")):
            for page, line in lines:
                if sym in line:
                    cur = _field(code, line[:120], page)
                    break
            if cur["value"]:
                break
    result["currency"] = cur

    amt = AMOUNT
    sub = _find_label_value(lines, r"\bsub[\s-]?total\b\s*(?:\([^)]*\))?\s*[:]?\s*", amt, last=True, amount=True)
    tax = _find_label_value(
        lines, r"\b(?:total\s+tax|tax\s+total|tax|vat|gst|sales\s+tax)\b[^0-9\-(€£₹$]*", amt, last=True, amount=True
    )
    total = _empty()
    for label in (r"\b(?:grand\s+total|total\s+due|amount\s+due|balance\s+due|total\s+amount)\b\s*(?:\([^)]*\))?\s*[:]?\s*",
                  r"(?<!sub)(?<!sub )(?<!sub-)\btotal\b(?!\s+tax)\s*(?:\([^)]*\))?\s*[:]?\s*"):
        total = _find_label_value(lines, label, amt, last=True, amount=True)
        if total["value"]:
            break
    for key, f in (("subtotal", sub), ("tax", tax), ("total", total)):
        if f["value"] is not None:
            f["value"] = _amount_value(f["value"])
        result[key] = f
    return result


class RulesProvider:
    name = "rules"
    model = "regex-baseline-v1"

    def extract_json(self, system_prompt: str, document_text: str, schema: dict, timeout: float) -> ProviderResponse:
        return ProviderResponse(text=json.dumps(extract_with_rules(document_text)), model=self.model)
