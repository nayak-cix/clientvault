"""Phase 2 tests: Database integration, grant hardening, pool recovery, and concurrency."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError, ProgrammingError

from app.api.dependencies import open_tenant_db_session
from app.core.config import AppSettings
from app.core.exceptions import PolicyViolationError, TenantContextError
from app.db.models.accounting import Client, Transaction
from app.main import create_app
from app.repositories.base import MembershipGovernanceRepository, TenantScopedRepository
from tests.conftest import ClusterUrls, SeededTenants


def test_role_grant_hardening_migration_0002(
    app_session_factory, migrator_engine
) -> None:
    with migrator_engine.connect() as conn:
        rev = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        assert rev >= "20261212_0002"

    # clientvault_app retains SELECT on permissions/role_permissions
    session = app_session_factory()
    try:
        with session.begin():
            perm_count = session.execute(text("SELECT count(*) FROM permissions")).scalar_one()
            # 14 Phase 1 baseline permissions + 7 MC-02B functional-GL/FX/reporting permissions
            assert perm_count == 21

            # Write to permissions must be denied
            with pytest.raises(ProgrammingError):
                session.execute(
                    text(
                        "INSERT INTO permissions (code, domain, description) VALUES ('evil:perm', 'x', 'y')"
                    )
                )
    finally:
        session.close()

    # Write to alembic_version must be denied for clientvault_app
    session2 = app_session_factory()
    try:
        with session2.begin():
            with pytest.raises(ProgrammingError):
                session2.execute(
                    text("UPDATE alembic_version SET version_num = 'tampered'")
                )
    finally:
        session2.close()


def test_open_tenant_db_session_commits_rolls_back_and_preserves_rls(
    pg_cluster: ClusterUrls, app_engine, seeded_tenants: SeededTenants
) -> None:
    settings = AppSettings(env="test", database_url=pg_cluster.app_url)
    app = create_app(settings=settings, engine_override=app_engine)

    from fastapi.testclient import TestClient

    with TestClient(app):
        container = app.state.container
        new_client_id = uuid.uuid4()

        # 1. Rollback on exception leaves zero partial writes and clears GUC
        with pytest.raises(RuntimeError, match="forced failure"):
            with open_tenant_db_session(container, seeded_tenants.firm_a_id) as session:
                session.execute(
                    text(
                        """
                        INSERT INTO clients (id, firm_id, client_code, legal_name, functional_currency)
                        VALUES (:id, :f, 'ROLLBACK-01', 'Rolled Back Client', 'INR')
                        """
                    ),
                    {"id": new_client_id, "f": seeded_tenants.firm_a_id},
                )
                raise RuntimeError("forced failure")

        # 2. Verify rolled back and Firm B cannot see Firm A
        with open_tenant_db_session(container, seeded_tenants.firm_a_id) as session:
            exists = session.execute(
                text("SELECT count(*) FROM clients WHERE id = :id"),
                {"id": new_client_id},
            ).scalar_one()
            assert exists == 0

            class _ClientRepo(TenantScopedRepository[Client]):
                model = Client

            repo = _ClientRepo(session, seeded_tenants.firm_a_id)
            assert repo.count_all() >= 1
            distinct_firms = session.execute(
                text("SELECT DISTINCT firm_id FROM clients")
            ).scalars().all()
            assert distinct_firms == [seeded_tenants.firm_a_id]

            # Mismatched firm_id triggers TenantContextError
            with pytest.raises(TenantContextError):
                _ClientRepo(session, seeded_tenants.firm_b_id)


def test_connection_invalidation_and_pool_recovery(
    pg_cluster: ClusterUrls, seeded_tenants: SeededTenants
) -> None:
    from app.db.session import create_db_engine
    from sqlalchemy.orm import sessionmaker

    isolated_engine = create_db_engine(pg_cluster.app_url, pool_size=2, max_overflow=0)
    super_url = f"postgresql+psycopg://postgres@127.0.0.1:{pg_cluster.port}/{pg_cluster.db_name}"
    super_eng = create_engine(super_url, future=True)
    factory = sessionmaker(bind=isolated_engine, expire_on_commit=False, future=True)

    try:
        from app.db.session import tenant_session

        # Kill the active backend PID mid-transaction -> expect OperationalError
        with pytest.raises(OperationalError):
            with tenant_session(factory, seeded_tenants.firm_a_id) as session:
                pid = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
                with super_eng.begin() as sconn:
                    sconn.execute(
                        text("SELECT pg_terminate_backend(:pid)"),
                        {"pid": pid},
                    )
                session.execute(text("SELECT 1"))

        # Pool must recover cleanly via pool_pre_ping=True on next checkout
        with tenant_session(factory, seeded_tenants.firm_b_id) as session:
            names = session.execute(text("SELECT legal_name FROM clients")).scalars().all()
            assert names == ["Beacon Logistics Inc."]
    finally:
        super_eng.dispose()
        isolated_engine.dispose()


def test_concurrent_tenant_requests_preserve_isolation(
    app_session_factory, seeded_tenants: SeededTenants
) -> None:
    from app.db.session import tenant_session

    def _query_firm(firm_id: uuid.UUID, expected_name: str, forbidden_name: str) -> bool:
        with tenant_session(app_session_factory, firm_id) as session:
            names = session.execute(text("SELECT legal_name FROM clients")).scalars().all()
            firms = session.execute(text("SELECT DISTINCT firm_id FROM clients")).scalars().all()
            return (
                firms == [firm_id]
                and expected_name in names
                and forbidden_name not in names
            )

    tasks = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for i in range(18):
            if i % 2 == 0:
                tasks.append(
                    pool.submit(
                        _query_firm,
                        seeded_tenants.firm_a_id,
                        "Northstar Components Pvt. Ltd.",
                        "Beacon Logistics Inc.",
                    )
                )
            else:
                tasks.append(
                    pool.submit(
                        _query_firm,
                        seeded_tenants.firm_b_id,
                        "Beacon Logistics Inc.",
                        "Northstar Components Pvt. Ltd.",
                    )
                )

    assert all(fut.result() for fut in tasks)


def test_membership_governance_and_posted_tx_scope_guards(
    pg_cluster: ClusterUrls, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    from app.db.session import tenant_session

    # Create a custom role under Firm B and confirm Firm A cannot assign it
    firm_b_role_id = uuid.uuid4()
    with tenant_session(app_session_factory, seeded_tenants.firm_b_id) as session:
        session.execute(
            text(
                """
                INSERT INTO roles (id, firm_id, code, name, is_system)
                VALUES (:id, :fb, 'custom_b_role', 'Firm B Custom Role', false)
                """
            ),
            {"id": firm_b_role_id, "fb": seeded_tenants.firm_b_id},
        )

    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as session:
        # Cross-tenant role is invisible under RLS -> NotFoundError, and even if visible -> PolicyViolationError
        with pytest.raises((PolicyViolationError, Exception)):
            MembershipGovernanceRepository.verify_role_assignable(
                session,
                firm_id=seeded_tenants.firm_a_id,
                role_id=firm_b_role_id,
            )

        # System role is assignable
        partner_role = uuid.UUID("10000000-0000-4000-8000-000000000002")
        role = MembershipGovernanceRepository.verify_role_assignable(
            session,
            firm_id=seeded_tenants.firm_a_id,
            role_id=partner_role,
        )
        assert role.is_system is True

        # Posted transaction scope immutability check
        tx = session.get(Transaction, seeded_tenants.tx_a_id)
        assert tx is not None
        with pytest.raises(PolicyViolationError):
            MembershipGovernanceRepository.assert_posted_transaction_scope_immutable(
                tx,
                target_client_id=uuid.uuid4(),
                target_period_id=tx.period_id,
            )
