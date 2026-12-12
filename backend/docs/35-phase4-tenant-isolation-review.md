# ClientVault Phase 4 — Tenant Isolation Review

## Database & Repository Guarantees

1. **No RLS Bypass**: Every Phase 4 read and write opens `tenant_session(session_factory, ctx.active_firm_id)` using the non-superuser `clientvault_app` role (`NOBYPASSRLS`).
2. **Transaction-Local GUC**: `app.current_firm_id` is applied with `set_config(..., is_local=true)` and scrubbed via pooled session checkin handlers.
3. **New Table Isolation (`idempotency_records`)**: Migration `20261212_0004` enables `ROW LEVEL SECURITY` + `FORCE ROW LEVEL SECURITY` with `rls_idempotency_records_tenant_isolation` enforcing `firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid`, verified by direct cross-tenant SQL tests.
4. **Composite Foreign Keys & Cross-Client Checks**: Every cross-entity reference (`period_id`, `gl_account_id`, `financial_account_id`, `transaction_id`, `document_id`, `exception_id`, `reconciliation_match_id`) uses `(firm_id, id)` composite foreign keys in PostgreSQL plus explicit `client_id` equality checks in services.
5. **Least-Privilege Grants**: `clientvault_app` holds `SELECT, INSERT, UPDATE` on `idempotency_records` (no `DELETE`, `TRUNCATE`, or DDL grants).

## API Boundary Isolation

- All Phase 4 schemas omit `firm_id` on write inputs (`extra="forbid"`).
- `active_firm_id` is derived exclusively from the verified server-side session (`AuthContext`) after firm-context selection against an active `FirmMembership`.
- Cross-tenant resource lookups deterministically return `404 Not Found` (hidden by RLS) without confirming existence across firms.
