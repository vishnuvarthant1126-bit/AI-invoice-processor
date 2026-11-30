# Validation rules

Run by `scripts/invoice.py check` and again by `export`. Severity:
**error** blocks approval until corrected (or the invoice is rejected);
**warning** needs the user's explicit acknowledgement (`--ack-warnings`);
**info** is shown, no action needed.

| Rule | Severity |
|---|---|
| Vendor, invoice number, date, currency or total missing | error |
| Subtotal or tax missing (total can't be fully checked) | warning |
| Date unparseable or ambiguous day/month (`03/04/2026`) | error |
| Date before 2000 or more than 60 days ahead | error |
| Date in the future (within 60 days) | warning |
| Amount negative, unparseable or ambiguous (`2.000`) | error |
| Currency not a supported ISO 4217 code | error |
| \|subtotal + tax − total\| > 0.02 | error ("arithmetic mismatch") |
| …but a discount / shipping / freight / rounding line with an amount is present | warning ("total unresolved") |
| More than one currency mentioned in the document | warning |
| Same vendor + invoice number already in the ledger | error |
| Same file (SHA-256) already in the ledger | export refused |
| AI value has no evidence, or its evidence isn't in the document text | warning |
| OCR confidence < 60 or garbled text | warning |
| Too little readable text | error until the user enters values manually |

Evidence checks apply only to values the agent extracted; values the user typed with
`--set` are the user's own and aren't checked against quotes.

Supported currencies: USD EUR GBP INR SGD AUD CAD NZD JPY CNY HKD CHF SEK NOK DKK MYR IDR THB
PHP VND KRW AED SAR ZAR BRL MXN.

Number formats handled: `1,234.56`, `1.234,56`, `1,23,456.00` (Indian grouping), `(120.00)`
for negatives. A lone `2.000` is ambiguous (2 or 2000) and is never guessed.
