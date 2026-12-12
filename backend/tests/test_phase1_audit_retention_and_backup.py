"""Phase 1 tests: Audit immutability, retention/legal-hold enforcement, and backup restore."""

from __future__ import annotations

import subprocess
import tempfile
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError

from app.db.session import tenant_session
from tests.conftest import ClusterUrls, PG_BIN, SeededTenants


def test_audit_event_immutable_for_app_and_migrator(
    pg_cluster: ClusterUrls, app_session_factory, migrator_engine, seeded_tenants: SeededTenants
) -> None:
    audit_id = uuid.uuid4()
    corr_id = uuid.uuid4()
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
        s.execute(
            text(
                """
                INSERT INTO audit_events
                  (id, firm_id, actor_user_id, actor_membership_id, actor_role, action,
                   entity_type, entity_id, correlation_id, event_hash)
                VALUES
                  (:id, :f, :u, :m, 'partner_approver', 'exception.reviewed',
                   'exception', :eid, :corr, :ehash)
                """
            ),
            {
                "id": audit_id,
                "f": seeded_tenants.firm_a_id,
                "u": seeded_tenants.admin_user_a_id,
                "m": seeded_tenants.admin_membership_a_id,
                "eid": seeded_tenants.exc_a_id,
                "corr": corr_id,
                "ehash": "e" * 64,
            },
        )

    # 1. Runtime app role cannot UPDATE or DELETE audit_events (revoked privilege)
    with pytest.raises(ProgrammingError):
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.execute(
                text("UPDATE audit_events SET action = 'tampered' WHERE id = :id"),
                {"id": audit_id},
            )

    with pytest.raises(ProgrammingError):
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.execute(
                text("DELETE FROM audit_events WHERE id = :id"),
                {"id": audit_id},
            )

    # 2. Migrator role under FORCE RLS sees 0 rows for DELETE/UPDATE (no delete/update policy)
    with migrator_engine.begin() as conn:
        conn.execute(
            text("SELECT set_config('app.current_firm_id', :f, true)"),
            {"f": str(seeded_tenants.firm_a_id)},
        )
        res = conn.execute(
            text("DELETE FROM audit_events WHERE id = :id"),
            {"id": audit_id},
        )
        assert res.rowcount == 0

    # 3. Even a BYPASSRLS superuser is blocked by BEFORE UPDATE OR DELETE trigger
    super_url = f"postgresql+psycopg://postgres@127.0.0.1:{pg_cluster.port}/{pg_cluster.db_name}"
    super_eng = create_engine(super_url, future=True)
    try:
        with pytest.raises(DBAPIError, match="append-only and immutable"):
            with super_eng.begin() as conn:
                conn.execute(
                    text("DELETE FROM audit_events WHERE id = :id"),
                    {"id": audit_id},
                )
    finally:
        super_eng.dispose()

    # Confirm audit record remains intact
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
        still_there = s.execute(
            text("SELECT count(*) FROM audit_events WHERE id = :id"),
            {"id": audit_id},
        ).scalar_one()
        assert still_there == 1


def test_legal_hold_and_retention_deletion_controls(
    app_session_factory, seeded_tenants: SeededTenants
) -> None:
    # Document with legal_hold = true cannot be soft-deleted
    with pytest.raises(DBAPIError, match="legal_hold"):
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.execute(
                text("UPDATE documents SET deleted_at = timezone('UTC', now()) WHERE id = :id"),
                {"id": seeded_tenants.doc_a_id},
            )

    # Deletion record enforces separation of duties between requester and approver
    with pytest.raises(IntegrityError):
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.execute(
                text(
                    """
                    INSERT INTO deletion_records
                      (firm_id, retention_policy_id, subject_type, subject_id, legal_basis,
                       status, requested_by_membership_id, approved_by_membership_id)
                    VALUES
                      (:f, :rid, 'document', :did, 'DPDP', 'approved', :m1, :m1)
                    """
                ),
                {
                    "f": seeded_tenants.firm_a_id,
                    "rid": seeded_tenants.retention_a_id,
                    "did": seeded_tenants.doc_a_id,
                    "m1": seeded_tenants.admin_membership_a_id,
                },
            )


def test_pg_dump_and_pg_restore_roundtrip(
    pg_cluster: ClusterUrls, seeded_tenants: SeededTenants
) -> None:
    pg_dump = PG_BIN / "pg_dump"
    pg_restore = PG_BIN / "pg_restore"
    psql = PG_BIN / "psql"

    with tempfile.TemporaryDirectory(prefix="cv_backup_") as bdir:
        dump_file = Path(bdir) / "clientvault_test.dump"
        subprocess.run(
            [
                str(pg_dump),
                "-h", "127.0.0.1",
                "-p", str(pg_cluster.port),
                "-U", "postgres",
                "-Fc",
                "-f", str(dump_file),
                pg_cluster.db_name,
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        assert dump_file.exists() and dump_file.stat().st_size > 0

        # Ensure pgcrypto extension exists in restore target before non-superuser restore
        subprocess.run(
            [
                str(psql),
                "-h", "127.0.0.1",
                "-p", str(pg_cluster.port),
                "-U", "postgres",
                "-d", pg_cluster.restore_db_name,
                "-c", "CREATE EXTENSION IF NOT EXISTS pgcrypto;",
            ],
            check=True,
            capture_output=True,
        )

        subprocess.run(
            [
                str(pg_restore),
                "-h", "127.0.0.1",
                "-p", str(pg_cluster.port),
                "-U", "postgres",
                "--no-owner",
                "-d", pg_cluster.restore_db_name,
                str(dump_file),
            ],
            check=True,
            capture_output=True,
            text=True,
        )

        restore_app_url = f"postgresql+psycopg://clientvault_app:app_test_pw@127.0.0.1:{pg_cluster.port}/{pg_cluster.restore_db_name}"
        eng = create_engine(restore_app_url, future=True)
        try:
            with eng.begin() as conn:
                conn.execute(
                    text("SELECT set_config('app.current_firm_id', :f, true)"),
                    {"f": str(seeded_tenants.firm_a_id)},
                )
                client_names = conn.execute(
                    text("SELECT legal_name FROM clients")
                ).scalars().all()
                assert client_names == ["Northstar Components Pvt. Ltd."]
        finally:
            eng.dispose()
