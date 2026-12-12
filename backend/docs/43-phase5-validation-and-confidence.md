# ClientVault Phase 5 — Validation & Confidence Methodology

Implemented in [validation.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/ai/validation.py) as an independent deterministic layer executing after extraction and before persistence.

## Deterministic Verification Rules (`_TOLERANCE = Decimal("0.0100")`)

- **Invoice / Note Checks**: Required `invoice_number` & `total`; date consistency (`due_date >= invoice_date`); line item `quantity * unit_price == amount`; `sum(line_items) - discount == subtotal`; `subtotal + tax == total`; duplicate `invoice_number` detection against non-rejected prior `extraction_runs` in the same firm.
- **Bank / Gateway Statement Checks**: Period validity (`period_end >= period_start`); opening/closing balance presence; sequential `running = running + credit - debit` continuity check per row and final `closing_balance` equality check even if row transactions are absent.
- **Receipt / Expense Checks**: Required `total`; `subtotal + tax == total`.
- **Payroll Checks**: Required `gross_pay` and `net_pay`; `gross_pay - deductions - taxes == net_pay`.
- **Cross-Field & Security Checks**: ISO-4217 currency presence, OCR warning propagation, and prompt-injection signal flagging.

## Five-Axis Confidence Separation & Review Routing

`ExtractionRun.confidence_breakdown` explicitly separates:
1. `ocr_confidence` (and threshold check against `ocr_confidence_review_threshold`)
2. `extraction_confidence` (`0.7 * avg_field_conf + 0.3 * populated_ratio` — non-probabilistic coverage signal)
3. `deterministic_validation_status` (`passed` | `failed`)
4. `cross_document_consistency` (`consistent` | `conflict`)
5. `human_review_status` (`needs_review` | `validation_failed`)

`requires_human_review` always defaults to `True`; extractions never self-promote to `approved` regardless of confidence score.
