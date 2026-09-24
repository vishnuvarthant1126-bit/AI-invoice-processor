### Extraction evaluation - provider `rules` (regex-baseline-v1), prompt `extraction-v1`, split `dev`

Generated 2026-09-24T04:45:41+00:00. **Sample size: n = 7 documents, 49 fields.** Values are compared BEFORE human correction against `data/ground_truth.csv`.

| Metric | Result |
|---|---|
| Overall field accuracy | 100.0% (49/49) |
| Documents with all 7 fields correct | 100.0% (7/7) |
| Manual review required (policy) | 100.0% (7/7) |
| Documents flagged with >=1 warning | 42.9% (3/7) |
| Documents blocked from approval until corrected | 28.6% (2/7) |
| Extraction failures | 0.0% (0/7) |
| Processing time per document (mean / median / max) | 0.803s / 0.02s / 3.137s |
| API cost | not available (provider reported no token usage or prices not configured) |

#### Accuracy by field

| Field | Exact match |
|---|---|
| vendor | 100.0% (7/7) |
| invoice_number | 100.0% (7/7) |
| invoice_date | 100.0% (7/7) |
| currency | 100.0% (7/7) |
| subtotal | 100.0% (7/7) |
| tax | 100.0% (7/7) |
| total | 100.0% (7/7) |

#### Error types (field level)

- none

#### Per document

| Sample | OCR pages | Status | Wrong/missing fields | Warnings | Seconds |
|---|---|---|---|---|---|
| inv_001 (dev) | - | review_required | all correct | - | 0.028 |
| inv_002 (dev) | - | review_required | all correct | - | 0.018 |
| inv_004 (dev) | - | review_required | all correct | error:arithmetic_mismatch(total) | 0.019 |
| inv_005 (dev) | - | review_required | all correct | error:missing_field(invoice_number) | 0.016 |
| inv_006 (dev) | - | review_required | all correct | warning:total_unresolved(total) | 0.02 |
| inv_007 (dev) | [1] | review_required | all correct | - | 2.385 |
| inv_009 (dev) | [1] | review_required | all correct | - | 3.137 |
