# ClientVault Phase 5 — Validation & Confidence Methodology

Implemented in [validation.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/ai/validation.py) as an independent deterministic layer executing after extraction and before persistence.

## Deterministic Verification Rules (`_TOLERANCE = Decimal("0.0100")`)

- **Invoice / Note Checks**: Required `invoice_number` & `total`; date consistency (`due_date >= invoice_date`); line item `quantity * unit_price == amount`; document-level discount validation against `subtotal` (see policy below); independent `subtotal + tax == total`; duplicate `invoice_number` detection against non-rejected prior `extraction_runs` in the same firm.
- **ClientVault Document-Level Discount Accounting Contract (Internal Validation Policy)**:
  - The following rules define **ClientVault's internal deterministic validation policy** for extracted documents (not a universal accounting standard or jurisdictional tax rule):
  - Document-level `discount_amount` applies solely to the aggregate line-item subtotal and is never allocated across individual `line_items` unless the source document explicitly provides line-level allocations. Mixed-sign line items never trigger invented line-level allocations.
  - **Sales invoices, purchase invoices, and debit notes**: `expected_subtotal = sum(line_item.amount) - abs(discount_amount)`.
  - **Negative-signed credit notes** (`credit_note_sign_convention == "negative_signed"`): `expected_subtotal = sum(line_item.amount) + abs(discount_amount)`.
  - **Positive-magnitude credit notes** (`credit_note_sign_convention == "positive_magnitude"`): `expected_subtotal = sum(line_item.amount) - abs(discount_amount)`.
  - **Convention determination & ambiguity handling**: A credit-note sign convention is established **only through an explicit, recognized source declaration**. Otherwise, the convention remains unavailable (`None`) or `"ambiguous"` (when mixed-sign, conflicting, or contradictory evidence exists), and discount-dependent validation requires human review. Uniform line-item sign patterns, `sum(line_item.amount)`, `subtotal`, `tax_amount`, and `total` never automatically establish a convention. When a credit note has a non-zero discount and `credit_note_sign_convention` is `None` or `"ambiguous"`, validation skips discount-dependent subtotal comparison, emits `missing_credit_note_sign_convention` or `ambiguous_credit_note_sign_convention`, fails (`validation_failed`), and retains `requires_human_review = True`. When no non-zero discount exists and no contradiction is present, an absent convention (`None`) does not fail validation.
  - **Independent totals check & human corrections**: `subtotal + tax_amount == total` runs independently of line-item/discount validation. Human corrections (`POST /api/v1/ai/extractions/{run_id}/corrections`) update `effective_payload` only (never immutable `extracted_payload` or `extracted_fields`) and re-run deterministic validation so convention and arithmetic checks cannot be bypassed.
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
