### Extraction evaluation - provider `rules` (regex-baseline-v1), prompt `extraction-v1`, split `holdout`

Generated 2026-09-24T04:45:35+00:00. **Sample size: n = 5 documents, 35 fields.** Values are compared BEFORE human correction against `data/ground_truth.csv`.

| Metric | Result |
|---|---|
| Overall field accuracy | 91.4% (32/35) |
| Documents with all 7 fields correct | 60.0% (3/5) |
| Manual review required (policy) | 100.0% (5/5) |
| Documents flagged with >=1 warning | 60.0% (3/5) |
| Documents blocked from approval until corrected | 60.0% (3/5) |
| Extraction failures | 0.0% (0/5) |
| Processing time per document (mean / median / max) | 0.931s / 0.035s / 2.653s |
| API cost | not available (provider reported no token usage or prices not configured) |

#### Accuracy by field

| Field | Exact match |
|---|---|
| vendor | 80.0% (4/5) |
| invoice_number | 80.0% (4/5) |
| invoice_date | 100.0% (5/5) |
| currency | 100.0% (5/5) |
| subtotal | 100.0% (5/5) |
| tax | 80.0% (4/5) |
| total | 100.0% (5/5) |

#### Error types (field level)

- missing_value: 3

#### Per document

| Sample | OCR pages | Status | Wrong/missing fields | Warnings | Seconds |
|---|---|---|---|---|---|
| inv_003 (holdout) | - | review_required | all correct | - | 0.035 |
| inv_008 (holdout) | [1] | review_required | all correct | - | 2.653 |
| inv_010 (holdout) | - | review_required | vendor (expected 'Maple Ridge Consulting', got None) | error:missing_field(vendor), error:missing_field(currency) | 0.021 |
| inv_011 (holdout) | [1] | review_required | all correct | error:missing_field(invoice_date), error:arithmetic_mismatch(total) | 1.926 |
| inv_012 (holdout) | - | review_required | invoice_number (expected '=SUM(A1)-7', got None); tax (expected '51.87', got None) | error:missing_field(invoice_number), warning:missing_field(tax), info:arithmetic_unchecked(total) | 0.021 |
