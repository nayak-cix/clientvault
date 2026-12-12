# ClientVault Phase 4 — Financial Lifecycle & State Transitions

All business state machines are enforced at the service boundary alongside existing PostgreSQL triggers and check constraints.

## 1. Client (`clients.status`)

- Initial status: `active` or `onboarding`.
- Transitions:
  - `active <-> onboarding <-> inactive` via `PATCH /api/v1/clients/{client_id}`.
  - Non-archived -> `archived` via `POST /api/v1/clients/{client_id}/archive`.
  - `archived` is terminal (`PATCH` and `archive` return `409 Conflict`).

## 2. Accounting Period (`accounting_periods.close_status`)

Aligned with PostgreSQL trigger `cv_enforce_period_transition()` and optimistic `version` lock:

- `open -> in_progress -> in_review` via `PATCH /api/v1/periods/{period_id}`.
- `open | in_progress | in_review | reopened -> closed` via `POST /api/v1/periods/{period_id}/close` (requires `close:signoff`; stamps `closed_by_membership_id` and `closed_at`).
- `closed -> reopened` via `POST /api/v1/periods/{period_id}/reopen` (requires `close:signoff` and non-blank `reopened_reason`).
- `closed` blocks `PATCH` edits, new transaction registration, draft transaction edits, transaction posting, and new reconciliation runs (`409 Conflict`).

## 3. Financial Transaction (`transactions.status`)

Aligned with PostgreSQL trigger `cv_enforce_financial_immutability()`:

- `imported` (draft): Created by `POST /api/v1/transactions`; editable via `PATCH /api/v1/transactions/{id}`.
- `imported -> posted`: Transitioned by `POST /api/v1/transactions/{id}/post` (requires `adjustments:approve`; sets `posted_at` and optionally creates a posted `LedgerEntry`). Immutable thereafter at both API (`409`) and PostgreSQL trigger levels.
- `posted -> reconciled`: Transitioned atomically inside `ReconciliationService.register_match()` when `match_status='matched'` links `source_transaction_id`.

## 4. Document (`documents.processing_status`)

- `registered` (default) or `validated` on `POST /api/v1/documents`.
- `archived` reserved for retention/archival workflows.
- Phase 1 `cv_enforce_document_legal_hold()` trigger preserves legal-hold deletion protection.

## 5. Exception (`exceptions.status`)

Aligned with Phase 1 PostgreSQL trigger `cv_enforce_exception_transition()` (where `resolved` and `dismissed` are terminal database states) and guarded by optimistic `version`:

- `open` -> `{evidence_requested, reviewed, escalated, dismissed}`
- `evidence_requested` -> `{open, reviewed, escalated, dismissed}`
- `reviewed` -> `{approved, escalated, evidence_requested, dismissed}`
- `escalated` -> `{reviewed, approved, resolved, dismissed}`
- `approved` -> `{resolved}` (requires non-blank `resolution_notes`)
- `resolved`, `dismissed` -> `{}` (terminal)

## 6. Reconciliation Run (`reconciliation_runs.run_status`)

Guarded by optimistic `version`:

- `queued` -> `{running, failed}` (stamps `started_at`)
- `running` -> `{completed, failed}` (stamps `completed_at`; `completed` updates `FinancialAccount.last_reconciled_at`)
- `completed`, `failed` -> `{}` (finalized; rejects further match registration with `409 Conflict`).
