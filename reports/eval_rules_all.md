### Extraction evaluation - provider `rules` (regex-baseline-v1), prompt `extraction-v1`, split `all`

Generated 2026-09-24T04:45:30+00:00. **Sample size: n = 12 documents, 84 fields.** Values are compared BEFORE human correction against `data/ground_truth.csv`.

| Metric | Result |
|---|---|
| Overall field accuracy | 96.4% (81/84) |
| Documents with all 7 fields correct | 83.3% (10/12) |
| Manual review required (policy) | 100.0% (12/12) |
| Documents flagged with >=1 warning | 50.0% (6/12) |
| Documents blocked from approval until corrected | 41.7% (5/12) |
| Extraction failures | 0.0% (0/12) |
| Processing time per document (mean / median / max) | 0.87s / 0.023s / 3.32s |
| API cost | not available (provider reported no token usage or prices not configured) |

#### Accuracy by field

| Field | Exact match |
|---|---|
| vendor | 91.7% (11/12) |
| invoice_number | 91.7% (11/12) |
| invoice_date | 100.0% (12/12) |
| currency | 100.0% (12/12) |
| subtotal | 100.0% (12/12) |
| tax | 91.7% (11/12) |
| total | 100.0% (12/12) |

#### Error types (field level)

- missing_value: 3

#### Per document

| Sample | OCR pages | Status | Wrong/missing fields | Warnings | Seconds |
|---|---|---|---|---|---|
| inv_001 (dev) | - | review_required | all correct | - | 0.027 |
| inv_002 (dev) | - | review_required | all correct | - | 0.016 |
| inv_003 (holdout) | - | review_required | all correct | - | 0.024 |
| inv_004 (dev) | - | review_required | all correct | error:arithmetic_mismatch(total) | 0.018 |
| inv_005 (dev) | - | review_required | all correct | error:missing_field(invoice_number) | 0.018 |
| inv_006 (dev) | - | review_required | all correct | warning:total_unresolved(total) | 0.017 |
| inv_007 (dev) | [1] | review_required | all correct | - | 2.63 |
| inv_008 (holdout) | [1] | review_required | all correct | - | 2.342 |
| inv_009 (dev) | [1] | review_required | all correct | - | 3.32 |
| inv_010 (holdout) | - | review_required | vendor (expected 'Maple Ridge Consulting', got None) | error:missing_field(vendor), error:missing_field(currency) | 0.018 |
| inv_011 (holdout) | [1] | review_required | all correct | error:missing_field(invoice_date), error:arithmetic_mismatch(total) | 1.984 |
| inv_012 (holdout) | - | review_required | invoice_number (expected '=SUM(A1)-7', got None); tax (expected '51.87', got None) | error:missing_field(invoice_number), warning:missing_field(tax), info:arithmetic_unchecked(total) | 0.022 |
