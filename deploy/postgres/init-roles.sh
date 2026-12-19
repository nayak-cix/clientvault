#!/usr/bin/env bash
set -euo pipefail

# Idempotent PostgreSQL role & extension bootstrap for ClientVault.
# Executed by the official postgres entrypoint ONLY on fresh cluster initialization.
# Never weakens FORCE ROW LEVEL SECURITY or grants BYPASSRLS to application roles.

: "${POSTGRES_USER:?POSTGRES_USER must be set}"
: "${POSTGRES_DB:?POSTGRES_DB must be set}"
: "${POSTGRES_MIGRATOR_USER:=clientvault_migrator}"
: "${POSTGRES_MIGRATOR_PASSWORD:?POSTGRES_MIGRATOR_PASSWORD must be set}"
: "${CLIENTVAULT_APP_DB_USER:=clientvault_app}"
: "${CLIENTVAULT_APP_DB_PASSWORD:?CLIENTVAULT_APP_DB_PASSWORD must be set}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "postgres" \
  -v migrator_user="$POSTGRES_MIGRATOR_USER" \
  -v migrator_pw="$POSTGRES_MIGRATOR_PASSWORD" \
  -v app_user="$CLIENTVAULT_APP_DB_USER" \
  -v app_pw="$CLIENTVAULT_APP_DB_PASSWORD" \
  -v target_db="$POSTGRES_DB" <<'EOSQL'
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE', :'migrator_user', :'migrator_pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'migrator_user')
\gexec

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS', :'app_user', :'app_pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user')
\gexec

SELECT format('CREATE DATABASE %I OWNER %I', :'target_db', :'migrator_user')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'target_db')
\gexec

SELECT format('ALTER DATABASE %I OWNER TO %I', :'target_db', :'migrator_user')
\gexec
EOSQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v migrator_user="$POSTGRES_MIGRATOR_USER" \
  -v app_user="$CLIENTVAULT_APP_DB_USER" <<'EOSQL'
CREATE EXTENSION IF NOT EXISTS pgcrypto;
SELECT format('ALTER SCHEMA public OWNER TO %I', :'migrator_user')
\gexec
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- Controlled read-only audit-chain preflight helper for non-superuser migrations.
-- Runs as cluster superuser with SECURITY DEFINER and search_path pinned so
-- FORCE ROW LEVEL SECURITY on audit_events does not blind migration preflight
-- checks, without granting SUPERUSER or BYPASSRLS to any runtime or migrator role.
CREATE OR REPLACE FUNCTION public.cv_verify_audit_chain_preflight()
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_fork_count integer;
    v_genesis_dup_count integer;
    v_dup_hash_count integer;
    v_missing_genesis_firms integer;
    v_dangling_count integer;
    v_bad_tip_firms integer;
    v_unreachable_count integer;
    v_sample_firm text;
    v_sample_prev text;
    v_sample_event text;
BEGIN
    IF to_regclass('public.audit_events') IS NULL THEN
        RETURN;
    END IF;

    SELECT count(*), min(firm_id::text), min(prev_event_hash)
    INTO v_fork_count, v_sample_firm, v_sample_prev
    FROM (
        SELECT firm_id, prev_event_hash
        FROM public.audit_events
        WHERE prev_event_hash IS NOT NULL
        GROUP BY firm_id, prev_event_hash
        HAVING count(*) > 1
    ) forks;

    IF v_fork_count > 0 THEN
        RAISE EXCEPTION
            'Cannot create uq_audit_events_firm_prev_hash: detected % forked (firm_id, prev_event_hash) group(s) in audit_events (sample firm_id=%, prev_event_hash=%). Resolve duplicate chain links explicitly without deleting or rewriting immutable audit records.',
            v_fork_count, v_sample_firm, v_sample_prev;
    END IF;

    SELECT count(*), min(firm_id::text)
    INTO v_genesis_dup_count, v_sample_firm
    FROM (
        SELECT firm_id
        FROM public.audit_events
        WHERE prev_event_hash IS NULL
        GROUP BY firm_id
        HAVING count(*) > 1
    ) genesis_dups;

    IF v_genesis_dup_count > 0 THEN
        RAISE EXCEPTION
            'Cannot create uq_audit_events_firm_genesis: detected % firm(s) with multiple genesis (prev_event_hash IS NULL) audit_events (sample firm_id=%). Resolve duplicate genesis records explicitly without deleting or rewriting immutable audit records.',
            v_genesis_dup_count, v_sample_firm;
    END IF;

    SELECT count(*), min(firm_id::text), min(event_hash)
    INTO v_dup_hash_count, v_sample_firm, v_sample_prev
    FROM (
        SELECT firm_id, event_hash
        FROM public.audit_events
        GROUP BY firm_id, event_hash
        HAVING count(*) > 1
    ) dup_hashes;

    IF v_dup_hash_count > 0 THEN
        RAISE EXCEPTION
            'Audit chain preflight failed: detected % duplicate (firm_id, event_hash) group(s) in audit_events (sample firm_id=%, event_hash=%). Resolve duplicate hashes explicitly without deleting or rewriting immutable audit records.',
            v_dup_hash_count, v_sample_firm, v_sample_prev;
    END IF;

    SELECT count(*), min(firm_id::text)
    INTO v_missing_genesis_firms, v_sample_firm
    FROM (
        SELECT firm_id
        FROM public.audit_events
        GROUP BY firm_id
        HAVING count(*) FILTER (WHERE prev_event_hash IS NULL) = 0
    ) missing_gen;

    IF v_missing_genesis_firms > 0 THEN
        RAISE EXCEPTION
            'Audit chain preflight failed: detected % firm(s) with audit_events but no genesis event (prev_event_hash IS NULL) (sample firm_id=%). Resolve missing genesis chains explicitly without deleting or rewriting immutable audit records.',
            v_missing_genesis_firms, v_sample_firm;
    END IF;

    SELECT count(*), min(e.firm_id::text), min(e.prev_event_hash)
    INTO v_dangling_count, v_sample_firm, v_sample_prev
    FROM public.audit_events e
    WHERE e.prev_event_hash IS NOT NULL
      AND NOT EXISTS (
          SELECT 1
          FROM public.audit_events p
          WHERE p.firm_id = e.firm_id
            AND p.event_hash = e.prev_event_hash
      );

    IF v_dangling_count > 0 THEN
        RAISE EXCEPTION
            'Audit chain preflight failed: detected % dangling prev_event_hash reference(s) with no matching predecessor in the same firm (sample firm_id=%, prev_event_hash=%). Resolve dangling links explicitly without deleting or rewriting immutable audit records.',
            v_dangling_count, v_sample_firm, v_sample_prev;
    END IF;

    SELECT count(*), min(firm_id::text)
    INTO v_bad_tip_firms, v_sample_firm
    FROM (
        SELECT e.firm_id
        FROM public.audit_events e
        GROUP BY e.firm_id
        HAVING count(*) FILTER (
            WHERE NOT EXISTS (
                SELECT 1
                FROM public.audit_events s
                WHERE s.firm_id = e.firm_id
                  AND s.prev_event_hash = e.event_hash
            )
        ) <> 1
    ) bad_tips;

    IF v_bad_tip_firms > 0 THEN
        RAISE EXCEPTION
            'Audit chain preflight failed: detected % firm(s) without a single unique chain tip (sample firm_id=%). Resolve disconnected or cyclic chains explicitly without deleting or rewriting immutable audit records.',
            v_bad_tip_firms, v_sample_firm;
    END IF;

    WITH RECURSIVE chain_reach AS (
        SELECT
            e.firm_id,
            e.id,
            e.event_hash,
            ARRAY[e.id] AS visited_ids
        FROM public.audit_events e
        WHERE e.prev_event_hash IS NULL
        UNION ALL
        SELECT
            nxt.firm_id,
            nxt.id,
            nxt.event_hash,
            r.visited_ids || nxt.id
        FROM public.audit_events nxt
        JOIN chain_reach r
          ON nxt.firm_id = r.firm_id
         AND nxt.prev_event_hash = r.event_hash
        WHERE NOT (nxt.id = ANY(r.visited_ids))
    )
    SELECT count(*), min(e.firm_id::text), min(e.id::text)
    INTO v_unreachable_count, v_sample_firm, v_sample_event
    FROM public.audit_events e
    WHERE NOT EXISTS (
        SELECT 1
        FROM chain_reach r
        WHERE r.firm_id = e.firm_id
          AND r.id = e.id
    );

    IF v_unreachable_count > 0 THEN
        RAISE EXCEPTION
            'Audit chain preflight failed: detected % audit event(s) not reachable from their firm genesis event (sample firm_id=%, event_id=%). Resolve disconnected components explicitly without deleting or rewriting immutable audit records.',
            v_unreachable_count, v_sample_firm, v_sample_event;
    END IF;
END;
$$;

REVOKE ALL ON FUNCTION public.cv_verify_audit_chain_preflight() FROM PUBLIC;
SELECT format('REVOKE ALL ON FUNCTION public.cv_verify_audit_chain_preflight() FROM %I', :'app_user')
\gexec
SELECT format('GRANT EXECUTE ON FUNCTION public.cv_verify_audit_chain_preflight() TO %I', :'migrator_user')
\gexec
EOSQL
