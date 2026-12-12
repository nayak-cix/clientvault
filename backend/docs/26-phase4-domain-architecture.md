# ClientVault Phase 4 — Domain Architecture

Phase 4 builds ClientVault's six multi-tenant core financial-close and exception-intelligence business domains on top of the Phase 1 PostgreSQL 15 schema, Phase 2 layered FastAPI foundation, and Phase 3/3.1 IAM and security controls.

## Layered Boundaries

| Layer | Responsibility | Phase 4 Modules |
| :--- | :--- | :--- |
| **API Routers** (`backend/app/api/v1/`) | HTTP routing, header/query extraction, FastAPI dependency injection, OpenAPI metadata, thin pass-through only | `clients.py`, `periods.py`, `transactions.py`, `documents.py`, `exceptions.py`, `reconciliations.py` (mounted in `router.py`) |
| **Schemas** (`backend/app/schemas/`) | Strict Pydantic v2 validation (`extra="forbid"`), `Decimal` max-4-decimal constraints, ISO-4217 checks, response sanitization | `clients.py`, `periods.py`, `transactions.py`, `documents.py`, `exceptions.py`, `reconciliations.py` |
| **Services** (`backend/app/services/`) | Service-boundary RBAC (`AuthorizationService`), `tenant_session()` transactions, idempotency replay/conflict checks, state transitions, atomic `AuditService` logging | `client_service.py`, `period_service.py`, `transaction_service.py`, `document_service.py`, `exception_service.py`, `reconciliation_service.py` |
| **Repositories** (`backend/app/repositories/`) | Tenant-scoped SQLAlchemy 2.x persistence extending `TenantScopedRepository`, `WITH FOR UPDATE` locking, allowlisted sorting | `clients.py`, `periods.py`, `transactions.py`, `documents.py`, `exceptions.py`, `reconciliations.py`, `idempotency.py` |

## Implemented Domains (A–F)

- **Domain A — Client Management (`ClientService`)**: Firm-scoped client creation (idempotent), pagination/search, metadata updates, archival (`status='archived'`, no destructive delete when historical records exist), and operational status summary.
- **Domain B — Financial Period Management (`PeriodService`)**: Accounting period creation, date-range validation (`end_date >= start_date`), firm-configurable overlap prevention (`SystemConfiguration` key `accounting.allow_overlapping_periods`), optimistic concurrency (`version`), partner-only close and reopen with audit justification.
- **Domain C — Accounts & Transactions (`TransactionService`)**: Client-scoped GL `ChartOfAccount` and `FinancialAccount` registration, idempotent `Transaction` ingestion (`NUMERIC(18,4)` `Decimal`, ISO-4217 currency, closed-period & out-of-range guards, duplicate `external_transaction_ref` rejection), draft (`'imported'`) edits, and partner posting (`'posted'`) creating `LedgerEntry` records while enforcing immutability thereafter.
- **Domain D — Documents & Evidence (`DocumentService`)**: Validated document metadata registration (`original_filename` traversal blocking, MIME allowlist, 50 MiB limit, SHA-256 digest), opaque server-generated `storage_key` hiding internal paths/KMS key IDs from `DocumentResponse`, and `EvidenceLink` association to transactions, exceptions, and reconciliation matches.
- **Domain E — Exception Management (`ExceptionService`)**: Idempotent exception creation, multi-criteria filtering, ownership assignment (`AssignmentRecord`), comments/notes (`Comment`), controlled state machine aligned with Phase 1 PostgreSQL trigger `cv_enforce_exception_transition()`, optimistic concurrency, and consolidated activity timeline.
- **Domain F — Reconciliation Foundation (`ReconciliationService`)**: Idempotent `ReconciliationRun` registration, optimistic-locked run lifecycle (`queued -> running -> completed | failed`), recorded `ReconciliationMatch` persistence (no automated ML/AI matching in Phase 4), and atomic `'posted' -> 'reconciled'` transition for matched source transactions.

## Scope Boundary (Phase 5 Deferred)

LLM inference, OCR extraction, embeddings/vector search (RAG), cross-encoder reranking, predictive close analytics, autonomous exception resolution, and external ERP/bank API connectors are explicitly excluded from Phase 4.
