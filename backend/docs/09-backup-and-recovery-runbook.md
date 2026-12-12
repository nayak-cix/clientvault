# Backup and Recovery Runbook

## 1. Scope and Prerequisites

- **Database Engine**: PostgreSQL 15 (`pg_dump` / `pg_restore` from PostgreSQL 15 binaries).
- **Backup Directory**: Configured via `CLIENTVAULT_BACKUP_DIR` (defaults to `./storage/backups`, mounted to `/var/backups/clientvault` in `backend/docker-compose.yml`).
- **Encryption Key Reference**: Configured via `CLIENTVAULT_ENCRYPTION_KEY_ID` (`backend/app/db/config.py`). Key material and evidence file blobs are stored outside PostgreSQL.
- **Note**: Automated backup scheduling and encryption wrapper scripts are operational Phase 2+ concerns; Phase 1 validates manual `pg_dump -Fc` and `pg_restore --no-owner` roundtrip integrity.

## 2. Logical Backup Procedure (`pg_dump`)

Because tenant tables use `FORCE ROW LEVEL SECURITY`, backups must be executed by a role with `BYPASSRLS` or `SUPERUSER` (e.g., `postgres`) so all tenant rows are captured consistently across firms:

```bash
pg_dump \
  -h 127.0.0.1 \
  -p 5432 \
  -U postgres \
  -Fc \
  -f "${CLIENTVAULT_BACKUP_DIR:-./storage/backups}/clientvault_$(date -u +%Y%m%dT%H%M%SZ).dump" \
  clientvault
```

- `-Fc` produces PostgreSQL custom format (compressed, supports selective restore and `pg_restore --list`).
- Verify the resulting `.dump` file exists, is non-empty, and passes `pg_restore --list <file> > /dev/null`.

## 3. Recovery / Restore Procedure (`pg_restore`)

### Step 1: Prepare Target Database and Roles
Ensure `clientvault_migrator`, `clientvault_app`, and the target database exist, and install `pgcrypto` **before** restoring:

```sql
CREATE DATABASE clientvault_restore OWNER clientvault_migrator;
\c clientvault_restore
CREATE EXTENSION IF NOT EXISTS pgcrypto;
```

*(As verified in `backend/tests/test_phase1_audit_retention_and_backup.py`, `pgcrypto` must exist in the target database prior to running `pg_restore`.)*

### Step 2: Restore Dump
```bash
pg_restore \
  -h 127.0.0.1 \
  -p 5432 \
  -U postgres \
  --no-owner \
  -d clientvault_restore \
  /path/to/clientvault_backup.dump
```

### Step 3: Post-Restore Verification
1. Verify Alembic revision matches `20261209_0001`:
   ```sql
   SELECT version_num FROM alembic_version;
   ```
2. Verify all 27 tables and 24 RLS-forced tables are intact:
   ```sql
   SELECT relname, relrowsecurity, relforcerowsecurity
   FROM pg_class
   WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'
   ORDER BY relname;
   ```
3. Verify tenant isolation and `clientvault_app` access with `app.current_firm_id`:
   ```sql
   BEGIN;
   SELECT set_config('app.current_firm_id', '<known-firm-uuid>', true);
   SELECT count(*) FROM clients;
   COMMIT;
   ```
4. Verify triggers (`trg_audit_events_immutable`, `trg_transactions_immutable`, `trg_ledger_entries_immutable`, `trg_exceptions_transition`, `trg_periods_transition`, `trg_documents_legal_hold`) are active via `\d+ <table>`.

## 4. Docker Compose vs Native PostgreSQL 15 Notes

- **Docker Compose (`backend/docker-compose.yml`)**: Mounts `${CLIENTVAULT_BACKUP_DIR:-./storage/backups}:/var/backups/clientvault`. Live runtime verification via Docker Compose is **BLOCKED BY ENVIRONMENT** (no Docker daemon available on host).
- **Native PostgreSQL 15**: `pg_dump -Fc` and `pg_restore --no-owner` roundtrip into a clean database with `pgcrypto` and post-restore RLS verification are exercised directly by `test_pg_dump_and_pg_restore_roundtrip` against PostgreSQL 15.18.
