# ClientVault Phase 4 — Reconciliation Foundation

## Scope & Honest Capability Boundaries

Phase 4 implements the **persistence and workflow API foundation** (`ReconciliationService`, `ReconciliationRepository`) over the existing Phase 1 `reconciliation_runs` and `reconciliation_matches` tables:

- `POST /api/v1/reconciliations/runs`: Registers an idempotent reconciliation run (`queued`), computes `net_variance_amount = total_source_amount - total_ledger_amount` using exact `Decimal`, and rejects closed periods or mismatched financial-account currencies.
- `POST /api/v1/reconciliations/runs/{id}/status`: Transitions `queued -> running -> completed | failed` under `FOR UPDATE` + `version` optimistic locking, updating `FinancialAccount.last_reconciled_at` upon completion.
- `POST /api/v1/reconciliations/runs/{id}/matches`: Records `matched`, `unmatched`, or `partially_matched` determinations with explicit human/system `matching_rationale`, verifying both `source_transaction_id` and `ledger_entry_id` belong to the run's `(firm_id, client_id, period_id)` and matching currency. Recording `matched` atomically transitions a `posted` source transaction to `reconciled`.
- `GET /api/v1/reconciliations/runs` & `/{id}/matches`: Paginated/filtered firm-scoped reads (`reconciliation:read`).

No automated fuzzy matching engine, vector embedding similarity, or probabilistic ML scoring algorithm exists in Phase 4.
