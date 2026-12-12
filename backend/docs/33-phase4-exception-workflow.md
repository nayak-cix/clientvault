# ClientVault Phase 4 — Exception Management Workflow

## Core Capabilities (`ExceptionService`)

- **Creation & Deduplication**: `POST /api/v1/exceptions` validates active `Client`, client-owned `AccountingPeriod`, and optional `FinancialAccount`, `Transaction`, and `ReconciliationMatch` references, optionally enforcing 24h `Idempotency-Key` replay/conflict detection.
- **Filtering & Pagination**: `GET /api/v1/exceptions` filters by `client_id`, `period_id`, `severity`, `classification`, and `status`, sorting strictly by allowlisted columns (`created_at`, `ageing_started_at`, `severity`, `status`, `impact_amount`).
- **Ownership Assignment**: `POST /api/v1/exceptions/{id}/assign` requires `exceptions:assign`, verifies the assignee has an active `FirmMembership` in the same firm, appends an immutable `AssignmentRecord`, and audits the assignment.
- **Separation of Duties on Transitions**:
  - Moving to `reviewed` requires `exceptions:review` (`senior_accountant`+).
  - Moving to `approved`, `resolved`, or `dismissed` requires `exceptions:approve` (`partner_approver`+); `resolved` requires non-blank `resolution_notes`, which are saved atomically as a `Comment`.
  - Send-back / escalation loops remain controlled via `_VALID_EXCEPTION_TRANSITIONS`, while `resolved` and `dismissed` remain terminal per PostgreSQL trigger `cv_enforce_exception_transition()`.
- **Consolidated Activity History**: `GET /api/v1/exceptions/{id}/activity` aggregates `assignments`, `comments`, `evidence_links`, and `audit_events` sorted chronologically.
