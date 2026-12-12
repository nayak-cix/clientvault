# ClientVault Phase 5 — Financial Extraction Schemas

Implemented in [extraction.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/ai/extraction.py) using strict Pydantic v2 models (`ConfigDict(extra="forbid")`), `decimal.Decimal` (`4` decimal places), and `datetime.date` normalization.

## Supported Document Categories & Extracted Schemas

1. **Invoices & Notes (`sales_invoice`, `purchase_invoice`, `credit_note`, `debit_note`) — `ExtractedInvoicePayload`**:
   - `invoice_number`, `invoice_date`, `due_date`, `counterparty_name`, `tax_identifier`, `currency` (`^[A-Z]{3}$`), `line_items` (`InvoiceLineItem`: `description`, `quantity`, `unit_price`, `amount`, `tax_rate_pct`), `discount_amount`, `subtotal`, `tax_amount`, `total`, `outstanding_balance`.
2. **Bank & Payment Gateway Statements (`bank_statement`, `payment_gateway_statement`) — `ExtractedBankStatementPayload`**:
   - `institution_name`, `account_mask`, `currency`, `period_start`, `period_end`, `opening_balance`, `closing_balance`, `transactions` (`BankStatementTransactionRow`: `transaction_date`, `value_date`, `description`, `reference_number`, `debit`, `credit`, `running_balance`).
3. **Receipts & Expense Statements (`receipt`, `expense_statement`) — `ExtractedReceiptPayload`**:
   - `merchant`, `transaction_date`, `currency`, `subtotal`, `tax_amount`, `total`, `payment_method`, `expense_category_candidate`.
4. **Payroll (`payroll`) — `ExtractedPayrollPayload`**:
   - `pay_period_start`, `pay_period_end`, `employee_reference`, `currency`, `gross_pay`, `deductions`, `taxes`, `net_pay`, `employer_contributions`.

## Extraction Guarantees

- **Missing vs. Zero**: Unextracted numeric fields remain `None` (never coerced to `0.0000`), while explicit zeros in source documents parse as `Decimal("0.0000")`.
- **Non-Fabrication**: When a `ModelProvider` is active, LLM enrichment is restricted solely to missing scalar identity text confirmed verbatim inside the sanitized source text (`sec.sanitized_text`), never overwriting or inventing numeric values.
