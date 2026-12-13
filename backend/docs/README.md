# ClientVault Backend Documentation (Phases 1–5.1)

This directory contains the Phase 1 database, Phase 2 backend foundation, Phase 3 IAM/security, Phase 4 core financial-close API, Phase 5 AI document intelligence, and Phase 5.1 integration & reliability verification documentation for ClientVault. All documents describe the actual implemented codebase, migrations, and observed test results under `backend/`.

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

## Phase 4 — Core Business APIs

26. [Domain Architecture](./26-phase4-domain-architecture.md) — Modular Phase 4 router/schema/service/repository boundaries across Clients, Periods, Transactions, Documents, Exceptions, and Reconciliations.
27. [Domain Entity Mapping](./27-phase4-entity-mapping.md) — Mapping of Domains A–F onto Phase 1 schema plus targeted migration `20261212_0004` (`idempotency_records`, `documents.processing_status`, `evidence_links.transaction_id`).
28. [Phase 4 API Reference](./28-phase4-api-reference.md) — Complete `/api/v1/` endpoint inventory, HTTP conventions, pagination, filtering, and response envelopes.
29. [Authorization Matrix](./29-phase4-authorization-matrix.md) — Deny-by-default RBAC matrix across seeded system roles and 14 Phase 1 permissions enforced at router and service boundaries.
30. [Financial Lifecycle and States](./30-phase4-lifecycle-and-states.md) — Explicit state machines for clients, periods, transactions, documents, exceptions, and reconciliation runs.
31. [Transaction Integrity and Idempotency](./31-phase4-transaction-integrity-and-idempotency.md) — `NUMERIC(18,4)` `Decimal` precision, ISO-4217 checks, ACID boundaries, 24h idempotency registry, and `FOR UPDATE` / optimistic locking.
32. [Document and Evidence Security](./32-phase4-document-evidence-security.md) — Filename traversal/MIME/size validation, opaque storage references, response sanitization, and tenant-safe evidence linking.
33. [Exception Management Workflow](./33-phase4-exception-workflow.md) — Exception triage, ownership assignment, note logging, separation-of-duties transitions, and chronological activity history.
34. [Reconciliation Foundation](./34-phase4-reconciliation-foundation.md) — Reconciliation run and recorded match workflow APIs with honest capability boundaries.
35. [Phase 4 Tenant Isolation Review](./35-phase4-tenant-isolation-review.md) — `FORCE ROW LEVEL SECURITY` on `idempotency_records`, `tenant_session()` isolation, composite FKs, and cross-firm denial.
36. [Phase 4 STRIDE Threat Model](./36-phase4-stride-threat-model.md) — Threat analysis for financial tampering, IDOR, concurrent races, storage disclosure, and privilege escalation.
37. [Phase 4 Migration and Rollback](./37-phase4-migration-and-rollback.md) — Alembic revision `20261212_0004` upgrade/downgrade guide and recovery notes.
38. [Phase 4 Test Inventory and Results](./38-phase4-test-inventory-and-results.md) — Complete 50/50 Phase 1–4 acceptance suite inventory and verified PostgreSQL 15.18 counts.

## Phase 5 — AI Processing & Document Intelligence

39. [AI Architecture](./39-phase5-ai-architecture.md) — Modular AI subsystem boundaries, local-first adapters, and strict non-autonomous financial guardrails.
40. [Document Ingestion Security](./40-phase5-document-ingestion-security.md) — Streaming binary upload, signature verification, archive-bomb protection, opaque storage, and fail-closed ClamAV gating.
41. [OCR Abstraction](./41-phase5-ocr-abstraction.md) — Provider-independent OCR contract, text/PDF/XLSX readers, and scanned-image capability boundaries.
42. [Financial Extraction Schemas](./42-phase5-extraction-schemas.md) — Typed Pydantic v2 `Decimal` extraction models for invoices, bank statements, receipts, and payroll.
43. [Validation & Confidence Methodology](./43-phase5-validation-and-confidence.md) — Deterministic arithmetic/continuity rules and 5-axis non-calibrated confidence routing.
44. [Evidence Provenance](./44-phase5-evidence-provenance.md) — Page/snippet/bounding-box provenance tables and PostgreSQL append-only immutability triggers.
45. [Human Review Workflow](./45-phase5-human-review-workflow.md) — Append-only correction history, frozen AI snapshots, and separation-of-duties approvals.
46. [Exception Intelligence](./46-phase5-exception-intelligence.md) — Deterministic rules vs. isolated probabilistic hypotheses and `InvestigationRecord` integration.
47. [Reconciliation Assistance](./47-phase5-reconciliation-assistance.md) — Deterministic-first and configurable fuzzy match candidate scoring without ledger auto-mutation.
48. [Model Orchestration](./48-phase5-model-orchestration.md) — `ModelProvider` adapters (Disabled, Ollama, opt-in External HTTPS), timeouts, retries, and health checks.
49. [Prompt-Injection Threat Model](./49-phase5-prompt-injection-threat-model.md) — Delimiter isolation, injection signal detection, tool/SQL blocking, and SSRF controls.
50. [Background Processing](./50-phase5-background-processing.md) — PostgreSQL `background_jobs` queueing, idempotency keys, savepoint failure rollback, and retries.
51. [Data Retention & Privacy](./51-phase5-data-retention-and-privacy.md) — `FORCE RLS` across Phase 5 tables, append-only provenance guarantees, and migration `20261212_0005` rollback.
52. [Phase 5 API Reference](./52-phase5-api-reference.md) — `/api/v1/documents/upload` and `/api/v1/ai/*` endpoints, permissions, and conventions.
53. [Evaluation Dataset & Results](./53-phase5-evaluation-dataset-and-results.md) — Curated 5-document / 22-field synthetic benchmark (`Precision=1.0`, `Recall=1.0`, `F1=1.0`, `Validation=1.0`).
54. [Phase 5 Test Inventory & Results](./54-phase5-test-inventory-and-results.md) — Complete 57/57 Phase 1–5 acceptance suite counts and live vs. mocked verification status.


## Phase 5.1 — Integration & Reliability Verification

55. [Infrastructure Readiness Report](./55-phase5-1-infrastructure-readiness.md) — Audited host runtime, binaries, models, CPU/RAM/disk resources, and availability classification.
56. [Docker Compose Verification](./56-phase5-1-docker-compose-verification.md) — Static validation of Postgres Compose config and blocked daemon execution notes.
57. [Ollama Live Inference Verification](./57-phase5-1-ollama-live-verification.md) — Live CPU verification of `gemma3:1b` JSON extraction, timeouts, error modes, and `qwen3-vl:2b` CPU latency limits.
58. [Optical OCR Integration Verification](./58-phase5-1-optical-ocr-verification.md) — `TesseractOcrProvider`, Poppler `pdftoppm` rasterization, preprocessing, TSV bounding boxes, and missing-binary safety.
59. [ClamAV Daemon Verification](./59-phase5-1-clamav-daemon-verification.md) — `ClamAVDaemonScanner` (`zINSTREAM`), `HybridClamAVScanner`, and live `/usr/bin/clamscan` EICAR/clean benchmarks.
60. [Redis Integration Verification](./60-phase5-1-redis-verification.md) — PostgreSQL authoritative job independence and production fail-closed rate-limit outage behavior.
61. [End-to-End Processing Results](./61-phase5-1-end-to-end-results.md) — Complete 20-step E2E document upload -> ClamAV -> OCR -> `gemma3:1b` -> human review -> SoD -> audit run.
62. [Failure Recovery & Reliability](./62-phase5-1-failure-recovery-and-reliability.md) — Transient retries, `dead_letter` exhaustion, savepoint isolation, and DB/AV/LLM/Redis outage recovery.
63. [Phase 5.1 Security Verification](./63-phase5-1-security-verification.md) — RLS, RBAC, SoD, upload hygiene, EICAR detection, and prompt-injection safety summary.
64. [Performance Benchmark Report](./64-phase5-1-performance-benchmarks.md) — Raw latency, throughput, cold AV vs. socket timing, and traced memory benchmarks.
65. [Phase 5.1 Final Acceptance Report](./65-phase5-1-final-acceptance-report.md) — 62/62 regression & integration results, live vs. simulated breakdown, and production-readiness assessment.

## Phase 5.2 — Production Deployment Infrastructure & Hardening

66. [Production Deployment & Operations Guide](./66-phase5-2-production-deployment-guide.md) — Complete Linux Docker Compose architecture, PostgreSQL hardening, ClamAV daemon, Tesseract/Poppler OCR, External LLM API + firm consent, optional Ollama/Redis decisions, backup/restore DR, security controls, and production checklist.
