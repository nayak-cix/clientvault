# ClientVault Phase 4 — Transaction Integrity & Idempotency Design

## Financial Precision & Validation

- **Zero Floating-Point Usage**: Monetary amounts across schemas (`Client`, `AccountingPeriod.close_progress_pct`, `Transaction.amount`, `LedgerEntry.debit_amount`/`credit_amount`, `ExceptionRecord.impact_amount`, `ReconciliationRun` totals, `ReconciliationMatch` amounts) use Python `decimal.Decimal` mapped directly to PostgreSQL `NUMERIC(18,4)` (`NUMERIC(5,2)` for `close_progress_pct`).
- **Schema Bounds**: Positive transaction amounts validate `gt=Decimal("0"), max_digits=18, decimal_places=4`; currency codes enforce ISO-4217 uppercase 3-letter regex `^[A-Z]{3}$` backed by database `CHECK` constraints.
- **Account Consistency**: `FinancialAccount` and `Transaction` currency must match the parent `ChartOfAccount` / `FinancialAccount` currency (`422 ValidationError`), and `transaction_date` must fall within `[period.start_date, period.end_date]`.

## Idempotency Architecture

Phase 4 applies firm-scoped idempotency across mutating endpoints:

| Domain Operation | Storage Mechanism | Payload Conflict Detection | Retention / Expiry |
| :--- | :--- | :--- | :--- |
| `POST /api/v1/clients`, `/periods`, `/documents`, `/exceptions` (when `Idempotency-Key` header provided) | `idempotency_records` (`UNIQUE (firm_id, operation, idempotency_key)`) | Canonical SHA-256 `request_hash`; mismatch raises `409 Conflict` | `expires_at = now() + 24h`; expired keys may be cleanly overwritten |
| `POST /api/v1/transactions` | `transactions` (`UNIQUE (firm_id, idempotency_key)`) | `raw_payload_hash` + client/period/account/amount/currency/direction equality; mismatch raises `409 Conflict`; duplicate `(firm_id, financial_account_id, external_transaction_ref)` also raises `409 Conflict` | Retained as permanent financial ingestion record |
| `POST /api/v1/reconciliations/runs` | `reconciliation_runs` (`UNIQUE (firm_id, idempotency_key)`) | Normalized `4`-decimal canonical SHA-256 hash comparison; mismatch raises `409 Conflict` | Retained as reconciliation run audit record |

## Concurrency & Row Locking

- **Accounting Period Overlap Serialization**: `PeriodService.create_period()` acquires `SELECT ... FOR UPDATE` on the parent `Client` row before checking overlapping intervals and inserting, preventing concurrent period-creation races.
- **Transaction Posting**: `TransactionService.post_transaction()` locks the target `Transaction` row via `FOR UPDATE`, ensuring concurrent `POST /post` callers resolve deterministically as `[200, 409]`.
- **Optimistic Concurrency Control (`version`)**: `AccountingPeriod`, `ExceptionRecord`, and `ReconciliationRun` state transitions require an explicit `version` integer alongside `FOR UPDATE` row locking and increment `version` atomically on flush, rejecting stale writers with `409 Conflict`.
- **ACID Boundaries**: All business writes and `AuditService.record_firm_audit_event()` hash-chained log inserts execute inside a single `tenant_session(session_factory, firm_id)` transaction that rolls back completely if any constraint or validation fails.
