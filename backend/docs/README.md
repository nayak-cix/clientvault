# ClientVault Backend Documentation (Phases 1–3)

This directory contains the Phase 1 database, Phase 2 backend foundation, and Phase 3 IAM/security documentation for ClientVault. All documents describe the actual implemented codebase, migrations, and tests under `backend/`.

## Phase 1 — Database Foundation

1. [Entity Relationship Diagram (ERD)](./01-erd.md) — Visual Mermaid ERDs and cross-table relationship matrix for all 27 Phase 1 tables.
2. [Database Data Dictionary](./02-data-dictionary.md) — Complete column-level specification, data types, constraints, unique keys, indexes, and triggers across Phase 1 tables.
3. [Database Architecture and Audit Design](./03-architecture-and-audit-design.md) — Domain architecture, SQLAlchemy session and pool hygiene, trigger-enforced immutability, state machines, and seeded RBAC matrix.
4. [Architecture Decision Records (ADRs)](./04-adrs.md) — Recorded architectural decisions for multi-tenancy, financial precision, audit immutability, separation of duties, and role separation.
5. [STRIDE Threat Model](./05-stride-threat-model.md) — Phase 1 database threat analysis and explicit boundaries.
6. [Tenant Isolation and RLS Design](./06-tenant-isolation-and-rls.md) — Row-Level Security (`ENABLE` + `FORCE`), `app.current_firm_id` GUC handling, composite foreign keys, and pool checkin hygiene.
7. [Database Security Checklist](./07-security-checklist.md) — Verification status of implemented security controls, audit observations, and Phase 2 handoff items.
8. [Migration and Rollback Guide](./08-migration-and-rollback-guide.md) — Alembic migration execution, role privilege lifecycle (`pgcrypto`), and deterministic `downgrade` ordering.
9. [Backup and Recovery Runbook](./09-backup-and-recovery-runbook.md) — `pg_dump` / `pg_restore` operational procedures, target database prerequisites, and post-restore verification.
10. [Phase 1 Test Inventory and Results](./10-phase1-test-inventory-and-results.md) — Phase 1 verification inventory and acceptance gate counts.

## Phase 2 — Backend Foundation & Service Architecture

11. [Backend Architecture](./11-backend-architecture.md) — Layered FastAPI/Python 3.11+ package layout, dependency injection container, Redis evaluation, and background worker boundary.
12. [API Foundation](./12-api-foundation.md) — URI versioning (`/api/v1`), response/error envelopes, pagination/filtering conventions, health/readiness endpoints, and OpenAPI policy.
13. [Configuration and Secrets](./13-configuration-and-secrets.md) — Pydantic v2 `AppSettings`, environment-specific guardrails, secret handling, and deployment mode parity.
14. [Database Integration](./14-database-integration.md) — Phase 1 reuse, `open_tenant_db_session()`, pool recovery, and Phase 2 migration `20261212_0002`.
15. [Logging and Observability](./15-logging-and-observability.md) — Structured JSON/text logging, correlation/request ID propagation, secret redaction, and telemetry counters.
16. [Phase 2 Security Review](./16-phase2-security-review.md) — Implemented security controls, 18-standard compliance matrix, and explicit Phase 3+ deferrals.
17. [Phase 2 Test Inventory and Results](./17-phase2-test-inventory-and-results.md) — Phase 2 test inventory and combined Phase 1 + Phase 2 acceptance gate output.

## Phase 3 — Authentication, Identity Management, RBAC & Authorization Security

18. [Identity and Authentication Architecture](./18-identity-and-authentication-architecture.md) — Modular IAM architecture, invitation-only provisioning, multi-firm identity separation, and migration `20261212_0003`.
19. [Password and Session Security](./19-password-and-session-security.md) — Argon2id hashing, timing-safe login, opaque server-side sessions, cookies, CSRF, rotation, and recovery tokens.
20. [RBAC and Authorization Design](./20-rbac-and-authorization-design.md) — Deny-by-default authorization evaluator, system vs. custom roles, `FORCE RLS`, and anti-privilege-escalation controls.
21. [MFA and Account Recovery](./21-mfa-and-account-recovery.md) — AES-256-GCM encrypted TOTP enrollment, replay protection, single-use recovery codes, and deferred WebAuthn boundary.
22. [Authentication API Contracts](./22-authentication-api-contracts.md) — `/api/v1/auth` endpoint reference and `FirmLogin` frontend integration contract.
23. [Authentication Threat Model](./23-authentication-threat-model.md) — STRIDE threat analysis covering brute force, fixation, CSRF, MFA bypass, escalation, and concurrency races.
24. [Phase 3 Security Review](./24-phase3-security-review.md) — Verified IAM security controls, key management notes, and Phase 4+ boundaries.
25. [Phase 3 Test Inventory and Results](./25-phase3-test-inventory-and-results.md) — Phase 3 test inventory and full Phase 1 + Phase 2 + Phase 3 acceptance gate results.
