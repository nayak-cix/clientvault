# MC-02B — IAS 21 Functional-Currency Accounting API, Verification & Readiness Report

> **Alembic Head**: `20261219_0014` (revises `20261219_0013` → `20261218_0012`)
> **Scope**: `FX-AUD-004` only. Excludes Roadmap Phase 6 (Security & Reliability Hardening), Stage B (Full-System Validation), and MC-02C (`FX-AUD-005..015`).

## 1. Migration & Schema Summary

| Revision | Objects Added / Extended | Integrity & Security Controls |
|---|---|---|
| `20261219_0013` | `chart_of_accounts` (+5 cols), `entity_fx_policies`, `journal_entries`, `ledger_entries` (+22 cols, safe functional-currency backfill), `approval_decisions` (`+journal_entry`, `+fx_revaluation_run`), 7 RBAC permissions | `ENABLE/FORCE RLS`, fail-closed `app.current_firm_id`, `REVOKE DELETE` from `clientvault_app`, composite `(firm_id, id)` FKs, `cv_enforce_journal_immutability` (locks `requires_approval` at all statuses), extended `cv_enforce_financial_immutability`, `DEFERRABLE INITIALLY DEFERRED` balance triggers (`trg_journal_balance_on_je`, `trg_journal_balance_on_le`), DB SoD `CHECK`, non-superuser `FORCE RLS`-safe system-role permission seeding |
| `20261219_0014` | `fx_revaluation_runs`, `fx_revaluation_lines`, `settlement_allocations`, `presentation_translation_runs`, `presentation_translation_lines` | `ENABLE/FORCE RLS`, fail-closed `app.current_firm_id`, `REVOKE DELETE` (and `REVOKE UPDATE` on immutable line/allocation/translation tables), `cv_p5_immutable_provenance` triggers, unique idempotency keys, partial unique reversal index `uq_fxrev_posted_reversal_je` |

## 2. API & Service Surface

| Phase | Service | Endpoints |
|---|---|---|
| Phase 2 | `FunctionalLedgerService` | `GET /api/v1/fx/policies/effective`, `PUT /api/v1/fx/policies`, `PATCH /api/v1/accounts/chart-of-accounts/{coa_id}/classification`, `POST /api/v1/journals`, `GET /api/v1/journals`, `GET /api/v1/journals/{journal_id}` |
| Phase 3 | `FunctionalLedgerService`, `TransactionService` | `POST /api/v1/journals/recognize`, extended `POST /api/v1/transactions/{id}/post` (`counter_gl_account_id`, D1 legacy policy check, D7 cross-currency GL posting) |
| Phase 4 | `FxRevaluationService`, `PeriodService` | `POST /api/v1/fx/revaluations`, `GET /api/v1/fx/revaluations/{run_id}`, `POST /api/v1/fx/revaluations/{run_id}/approve-and-post`, `POST /api/v1/fx/revaluations/{run_id}/reverse`, D9 gate on `POST /api/v1/periods/{period_id}/close` |
| Phase 5 | `FxSettlementService` | `POST /api/v1/fx/settlements`, `GET /api/v1/fx/settlements/origin/{origin_ledger_entry_id}` |
| Phase 6 | `FunctionalLedgerService` | `POST /api/v1/journals/{journal_id}/submit`, `POST /api/v1/journals/{journal_id}/approve-and-post`, `POST /api/v1/journals/{journal_id}/reverse`, `POST /api/v1/journals/{journal_id}/supersede` |
| Phase 7 | `PresentationTranslationService` | `POST /api/v1/reporting/translations`, `POST /api/v1/reporting/consolidations` |

All new endpoints enforce `ClientAccessGrant` ABAC (including SQL `EXISTS` filtering on unfiltered lists and fail-closed multi-entity ABAC checks on consolidations), RBAC least-privilege permissions, pure `Decimal` math, ISO-4217 minor-unit precision, idempotency, advisory locks, and hash-chained `audit_events`.

## 3. Verification Evidence (Real PostgreSQL 15)

| Test Command / Suite | Result | Notes |
|---|---|---|
| `pytest tests/test_mc02b_phase2_functional_gl.py -v` | `3 passed, 0 failed` | RLS/grants/RBAC, deferred balance trigger, immutable `requires_approval`, DB SoD, CoA classification, FX policy, ABAC, `ExceptionRecord.impact_amount` fix |
| `pytest tests/test_mc02b_phases3_to_7_ias21.py -v` (3 + 1 rerun after test rationale fix) | `4 passed, 0 failed` | End-to-end Phases 3–7, D1–D10, D8 dual rounding caps, hyperinflation guard, `auto_reverse_next_period` settlement basis, net-investment OCI, concurrent settlement race (`[201, 409]`), supersession, consolidation ABAC |
| `pytest tests/test_phase1_schema_and_migrations.py tests/test_phase1_tenant_isolation_and_rls.py tests/test_phase1_audit_retention_and_backup.py tests/test_phase2_db_integration_and_lifecycle.py tests/test_audit_chain_concurrency.py tests/test_phase5_3_runtime_validation.py tests/test_mc02b_phase2_functional_gl.py tests/test_mc02b_phases3_to_7_ias21.py -v` | `41 passed, 1 skipped, 1 failed` (then the 1 failed test passed on rerun) | Includes `upgrade head -> downgrade base -> upgrade head`, non-superuser `clientvault_migrator` preflight, live `init-roles` entrypoint, `pg_dump`/`pg_restore`, RLS & concurrency |
| `pytest tests/test_phase6_rag_and_abac.py -v` | `5 passed, 0 failed` | Confirms standalone pass when isolated from shared session-DB records created by `test_mc*` |
| `pytest tests/ -q` (initial alphabetical full run) | `162 passed, 1 skipped, 12 failed` | 2 fixed in `20261219_0013` (`role_permissions` `FORCE RLS`), 1 fixed in `test_phase2_db_integration_and_lifecycle.py` (`14 -> 21` perms), 3 fixed in `test_mc02b_phases3_to_7_ias21.py` (unique rate sources + 5-char rationale), 6 pre-existing alphabetical shared-DB ordering dependencies verified green in chronological/standalone runs |
| `npx tsc --noEmit` | Exit code `0` | Zero TypeScript errors |

## 4. Known Limitations & Items Requiring Professional Accounting Validation

Automated test passage does **not** constitute a blanket IAS 21 compliance certification. Independent qualified accounting review is required for:

1. Determination of each client entity's functional currency (IAS 21.9–14) and formal prospective change workflows (IAS 21.35–37).
2. Monetary vs. non-monetary classification of edge-case CoA accounts (e.g., refundable deposits, deferred tax, contract assets/liabilities, IAS 21.16).
3. Designation of qualifying net-investment-in-foreign-operation items eligible for OCI treatment (IAS 21.32) and fair-value non-monetary items (IAS 21.23(c), IAS 21.30).
4. Assessment of exchange-rate volatility permitting period-average translation of income/expenses (IAS 21.40).
5. Hyperinflationary economies requiring IAS 29 restatement prior to translation (currently hard-blocked by `hyperinflation_flag=true`, IAS 21.42–43).
6. Intercompany eliminations and non-controlling interest allocations for multi-entity statutory consolidation (out of MC-02B scope).
7. Multi-hop FX triangulation (prohibited by policy per D6 / MC-01-08) and automated external FX market-data feed ingestion.
8. Existing pre-Phase 2 `DEF-004` (legacy Phase 4 REST endpoints lacking `ClientAccessGrant` ABAC) and `MC-02C` findings (`FX-AUD-005..015`).
