# ClientVault Phase 5 — Financial Extraction Schemas

Implemented in [extraction.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/ai/extraction.py) using strict Pydantic v2 models (`ConfigDict(extra="forbid")`), `decimal.Decimal` (`4` decimal places), and `datetime.date` normalization.

## Supported Document Categories & Extracted Schemas

1. **Invoices & Notes (`sales_invoice`, `purchase_invoice`, `credit_note`, `debit_note`) — `ExtractedInvoicePayload`**:
   - `invoice_number`, `invoice_date`, `due_date`, `counterparty_name`, `tax_identifier`, `currency` (`^[A-Z]{3}$`), `credit_note_sign_convention` (`"negative_signed" | "positive_magnitude" | "ambiguous" | None`), `line_items` (`InvoiceLineItem`: `description`, `quantity`, `unit_price`, `amount`, `tax_rate_pct`), `discount_amount`, `subtotal`, `tax_amount`, `total`, `outstanding_balance`.
2. **Bank & Payment Gateway Statements (`bank_statement`, `payment_gateway_statement`) — `ExtractedBankStatementPayload`**:
   - `institution_name`, `account_mask`, `currency`, `period_start`, `period_end`, `opening_balance`, `closing_balance`, `transactions` (`BankStatementTransactionRow`: `transaction_date`, `value_date`, `description`, `reference_number`, `debit`, `credit`, `running_balance`).
3. **Receipts & Expense Statements (`receipt`, `expense_statement`) — `ExtractedReceiptPayload`**:
   - `merchant`, `transaction_date`, `currency`, `subtotal`, `tax_amount`, `total`, `payment_method`, `expense_category_candidate`.
4. **Payroll (`payroll`) — `ExtractedPayrollPayload`**:
   - `pay_period_start`, `pay_period_end`, `employee_reference`, `currency`, `gross_pay`, `deductions`, `taxes`, `net_pay`, `employer_contributions`.

## Extraction Guarantees

- **Missing vs. Zero**: Unextracted numeric fields remain `None` (never coerced to `0.0000`), while explicit zeros in source documents parse as `Decimal("0.0000")`.
- **Precision & Rounding**: Monetary and quantity values normalize deterministically to 4 decimal places (`DECIMAL_SCALE = Decimal("0.0001")`, `ROUND_HALF_UP`) bounded to PostgreSQL `Numeric(18, 4)` (`<= 99999999999999.9999`); overflow or `InvalidOperation` returns `None` with raw text preserved for validation failure reporting.
- **Credit-Note Sign Convention (`credit_note_sign_convention`)**: Optional `Literal["negative_signed", "positive_magnitude", "ambiguous"]` field added additively under `SCHEMA_VERSION = "2026-12-phase5-v1"` (default `None` for non-credit-note documents and backward compatibility with historical `JSONB` snapshots). A credit-note sign convention is established only through an explicit, recognized source declaration; uniform line-item signs, aggregate line-item sums, `subtotal`, `tax_amount`, and `total` never automatically establish a convention. Conflicting declarations, mixed-sign evidence without an explicit declaration, or contradictory signs resolve to `"ambiguous"`, and otherwise the field remains `None`.
- **Non-Fabrication**: When a `ModelProvider` is active, LLM enrichment is restricted solely to missing scalar identity text confirmed verbatim inside the sanitized source text (`sec.sanitized_text`), never overwriting or inventing numeric values or allocating document-level discounts across line items.
