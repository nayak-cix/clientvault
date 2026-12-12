"""Phase 1 tests: Schema creation, Alembic upgrade/downgrade, RBAC seed, and constraints."""

from __future__ import annotations

import os
import subprocess
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.db.session import tenant_session
from tests.conftest import BACKEND_DIR, ClusterUrls, PG_BIN, SeededTenants


def test_all_domain_tables_and_rls_enabled(migrator_engine) -> None:
    expected_tables = {
        "firms", "users", "roles", "permissions", "role_permissions",
        "firm_memberships", "clients", "accounting_periods", "close_checklist_items",
        "chart_of_accounts", "financial_accounts", "transactions", "ledger_entries",
        "reconciliation_runs", "reconciliation_matches", "exceptions",
        "investigation_records", "documents", "evidence_links", "approval_decisions",
        "comments", "assignments", "audit_events", "background_jobs",
        "system_configurations", "retention_policies", "deletion_records",
    }
    with migrator_engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            )
        ).scalars().all()
        assert expected_tables.issubset(set(rows))

        rls_rows = conn.execute(
            text(
                """
                SELECT relname, relrowsecurity, relforcerowsecurity
                FROM pg_class
                WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'
                """
            )
        ).all()
        rls_map = {name: (rls, force) for name, rls, force in rls_rows}
        for tenant_table in expected_tables - {"users", "permissions", "role_permissions"}:
            assert rls_map[tenant_table] == (True, True), f"RLS missing on {tenant_table}"


def test_seeded_rbac_separation_of_duties(migrator_engine) -> None:
    with migrator_engine.connect() as conn:
        roles = set(
            conn.execute(text("SELECT code FROM roles WHERE is_system = true")).scalars().all()
        )
        assert roles == {
            "firm_admin",
            "partner_approver",
            "senior_accountant",
            "staff_preparer",
            "read_only_auditor",
        }

        preparer_perms = set(
            conn.execute(
                text(
                    """
                    SELECT p.code
                    FROM permissions p
                    JOIN role_permissions rp ON rp.permission_id = p.id
                    JOIN roles r ON r.id = rp.role_id
                    WHERE r.code = 'staff_preparer'
                    """
                )
            ).scalars().all()
        )
        assert "exceptions:approve" not in preparer_perms
        assert "adjustments:approve" not in preparer_perms
        assert "close:signoff" not in preparer_perms
        assert "exceptions:investigate" in preparer_perms


def test_check_constraints_currency_and_config_secrets(
    app_session_factory, seeded_tenants: SeededTenants
) -> None:
    with pytest.raises(IntegrityError):
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.execute(
                text(
                    """
                    INSERT INTO clients (firm_id, client_code, legal_name, functional_currency)
                    VALUES (:f, 'BAD-CCY', 'Invalid Currency Ltd', 'inr')
                    """
                ),
                {"f": seeded_tenants.firm_a_id},
            )

    with pytest.raises(IntegrityError):
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.execute(
                text(
                    """
                    INSERT INTO system_configurations (firm_id, config_key, config_value, is_secret)
                    VALUES (:f, 'api_key', '{"value":"not-allowed"}'::jsonb, true)
                    """
                ),
                {"f": seeded_tenants.firm_a_id},
            )


def test_alembic_downgrade_and_clean_reupgrade(pg_cluster: ClusterUrls) -> None:
    psql = PG_BIN / "psql"
    subprocess.run(
        [
            str(psql),
            "-h", "127.0.0.1", "-p", str(pg_cluster.port),
            "-U", "postgres", "-d", "postgres",
            "-c", "CREATE DATABASE clientvault_mig_cycle OWNER clientvault_migrator;",
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            str(psql),
            "-h", "127.0.0.1", "-p", str(pg_cluster.port),
            "-U", "postgres", "-d", "clientvault_mig_cycle",
            "-c", "ALTER USER clientvault_migrator WITH SUPERUSER;",
        ],
        check=True,
        capture_output=True,
    )
    cycle_url = f"postgresql+psycopg://clientvault_migrator:migrator_test_pw@127.0.0.1:{pg_cluster.port}/clientvault_mig_cycle"
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    old_url = os.environ.get("CLIENTVAULT_MIGRATOR_DATABASE_URL")
    os.environ["CLIENTVAULT_MIGRATOR_DATABASE_URL"] = cycle_url
    try:
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "head")
        eng = create_engine(cycle_url, future=True)
        with eng.connect() as conn:
            count = conn.execute(text("SELECT count(*) FROM roles WHERE is_system = true")).scalar_one()
            assert count == 5
        eng.dispose()
    finally:
        if old_url is not None:
            os.environ["CLIENTVAULT_MIGRATOR_DATABASE_URL"] = old_url
        subprocess.run(
            [
                str(psql),
                "-h", "127.0.0.1", "-p", str(pg_cluster.port),
                "-U", "postgres", "-d", "clientvault_mig_cycle",
                "-c", "ALTER USER clientvault_migrator WITH NOSUPERUSER NOBYPASSRLS;",
            ],
            check=True,
            capture_output=True,
        )
