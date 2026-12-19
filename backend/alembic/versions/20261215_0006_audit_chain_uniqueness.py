"""Enforce per-firm audit hash-chain uniqueness constraints.

Revision ID: 20261215_0006
Revises: 20261212_0005
Create Date: 2026-12-15 15:45:00+00:00
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20261215_0006"
down_revision: Union[str, None] = "20261212_0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Pre-flight check: audit_events is append-only and immutable, so never silently
    # delete or rewrite existing malformed/forked records. Validate full per-firm
    # graph connectivity and fail loudly with diagnostic detail if any anomaly exists.
    op.execute(
        """
        DO $$
        DECLARE
            v_has_rls_bypass boolean := false;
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
            SELECT (rolsuper OR rolbypassrls)
            INTO v_has_rls_bypass
            FROM pg_roles
            WHERE rolname = current_user;

            IF NOT COALESCE(v_has_rls_bypass, false) THEN
                IF to_regprocedure('public.cv_verify_audit_chain_preflight()') IS NOT NULL THEN
                    PERFORM public.cv_verify_audit_chain_preflight();
                    RETURN;
                END IF;
                RAISE EXCEPTION
                    'Migration 20261215_0006 preflight cannot verify audit_events under FORCE ROW LEVEL SECURITY as non-BYPASSRLS role %. Re-run deploy/postgres/init-roles.sh to install cv_verify_audit_chain_preflight() or execute this migration as a BYPASSRLS/SUPERUSER role.',
                    current_user;
            END IF;

            -- 1. Duplicate non-NULL (firm_id, prev_event_hash) -> forked links
            SELECT count(*), min(firm_id::text), min(prev_event_hash)
            INTO v_fork_count, v_sample_firm, v_sample_prev
            FROM (
                SELECT firm_id, prev_event_hash
                FROM audit_events
                WHERE prev_event_hash IS NOT NULL
                GROUP BY firm_id, prev_event_hash
                HAVING count(*) > 1
            ) forks;

            IF v_fork_count > 0 THEN
                RAISE EXCEPTION
                    'Cannot create uq_audit_events_firm_prev_hash: detected % forked (firm_id, prev_event_hash) group(s) in audit_events (sample firm_id=%, prev_event_hash=%). Resolve duplicate chain links explicitly without deleting or rewriting immutable audit records.',
                    v_fork_count, v_sample_firm, v_sample_prev;
            END IF;

            -- 2. Duplicate genesis (prev_event_hash IS NULL) within the same firm
            SELECT count(*), min(firm_id::text)
            INTO v_genesis_dup_count, v_sample_firm
            FROM (
                SELECT firm_id
                FROM audit_events
                WHERE prev_event_hash IS NULL
                GROUP BY firm_id
                HAVING count(*) > 1
            ) genesis_dups;

            IF v_genesis_dup_count > 0 THEN
                RAISE EXCEPTION
                    'Cannot create uq_audit_events_firm_genesis: detected % firm(s) with multiple genesis (prev_event_hash IS NULL) audit_events (sample firm_id=%). Resolve duplicate genesis records explicitly without deleting or rewriting immutable audit records.',
                    v_genesis_dup_count, v_sample_firm;
            END IF;

            -- 3. Duplicate event_hash within the same firm
            SELECT count(*), min(firm_id::text), min(event_hash)
            INTO v_dup_hash_count, v_sample_firm, v_sample_prev
            FROM (
                SELECT firm_id, event_hash
                FROM audit_events
                GROUP BY firm_id, event_hash
                HAVING count(*) > 1
            ) dup_hashes;

            IF v_dup_hash_count > 0 THEN
                RAISE EXCEPTION
                    'Audit chain preflight failed: detected % duplicate (firm_id, event_hash) group(s) in audit_events (sample firm_id=%, event_hash=%). Resolve duplicate hashes explicitly without deleting or rewriting immutable audit records.',
                    v_dup_hash_count, v_sample_firm, v_sample_prev;
            END IF;

            -- 4. Firms with audit events but no genesis event (prev_event_hash IS NULL)
            SELECT count(*), min(firm_id::text)
            INTO v_missing_genesis_firms, v_sample_firm
            FROM (
                SELECT firm_id
                FROM audit_events
                GROUP BY firm_id
                HAVING count(*) FILTER (WHERE prev_event_hash IS NULL) = 0
            ) missing_gen;

            IF v_missing_genesis_firms > 0 THEN
                RAISE EXCEPTION
                    'Audit chain preflight failed: detected % firm(s) with audit_events but no genesis event (prev_event_hash IS NULL) (sample firm_id=%). Resolve missing genesis chains explicitly without deleting or rewriting immutable audit records.',
                    v_missing_genesis_firms, v_sample_firm;
            END IF;

            -- 5. Non-NULL prev_event_hash with no matching event_hash in the same firm
            SELECT count(*), min(e.firm_id::text), min(e.prev_event_hash)
            INTO v_dangling_count, v_sample_firm, v_sample_prev
            FROM audit_events e
            WHERE e.prev_event_hash IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1
                  FROM audit_events p
                  WHERE p.firm_id = e.firm_id
                    AND p.event_hash = e.prev_event_hash
              );

            IF v_dangling_count > 0 THEN
                RAISE EXCEPTION
                    'Audit chain preflight failed: detected % dangling prev_event_hash reference(s) with no matching predecessor in the same firm (sample firm_id=%, prev_event_hash=%). Resolve dangling links explicitly without deleting or rewriting immutable audit records.',
                    v_dangling_count, v_sample_firm, v_sample_prev;
            END IF;

            -- 6. Each firm with audit_events must have exactly one chain tip (no successor)
            SELECT count(*), min(firm_id::text)
            INTO v_bad_tip_firms, v_sample_firm
            FROM (
                SELECT e.firm_id
                FROM audit_events e
                GROUP BY e.firm_id
                HAVING count(*) FILTER (
                    WHERE NOT EXISTS (
                        SELECT 1
                        FROM audit_events s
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

            -- 7. Every audit event must be reachable from its firm''s unique genesis event
            WITH RECURSIVE chain_reach AS (
                SELECT
                    e.firm_id,
                    e.id,
                    e.event_hash,
                    ARRAY[e.id] AS visited_ids
                FROM audit_events e
                WHERE e.prev_event_hash IS NULL
                UNION ALL
                SELECT
                    nxt.firm_id,
                    nxt.id,
                    nxt.event_hash,
                    r.visited_ids || nxt.id
                FROM audit_events nxt
                JOIN chain_reach r
                  ON nxt.firm_id = r.firm_id
                 AND nxt.prev_event_hash = r.event_hash
                WHERE NOT (nxt.id = ANY(r.visited_ids))
            )
            SELECT count(*), min(e.firm_id::text), min(e.id::text)
            INTO v_unreachable_count, v_sample_firm, v_sample_event
            FROM audit_events e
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
        END $$;
        """
    )

    op.create_index(
        "uq_audit_events_firm_prev_hash",
        "audit_events",
        ["firm_id", "prev_event_hash"],
        unique=True,
        postgresql_where=sa.text("prev_event_hash IS NOT NULL"),
    )
    op.create_index(
        "uq_audit_events_firm_genesis",
        "audit_events",
        ["firm_id"],
        unique=True,
        postgresql_where=sa.text("prev_event_hash IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_audit_events_firm_genesis", table_name="audit_events")
    op.drop_index("uq_audit_events_firm_prev_hash", table_name="audit_events")
