"""Phase 1 tests: Multi-tenant isolation, RLS enforcement, composite FKs, and pool safety."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app.db.session import tenant_session
from tests.conftest import SeededTenants


def test_rls_denies_reads_and_writes_without_tenant_context(
    app_session_factory, seeded_tenants: SeededTenants
) -> None:
    session = app_session_factory()
    try:
        with session.begin():
            clients = session.execute(text("SELECT id FROM clients")).all()
            exceptions = session.execute(text("SELECT id FROM exceptions")).all()
            assert clients == []
            assert exceptions == []

            with pytest.raises(ProgrammingError):
                session.execute(
                    text(
                        """
                        INSERT INTO clients (firm_id, client_code, legal_name, functional_currency)
                        VALUES (:f, 'NO-CTX', 'Unauthorized Tenant Insert', 'INR')
                        """
                    ),
                    {"f": seeded_tenants.firm_a_id},
                )
    finally:
        session.close()


def test_cross_tenant_read_update_delete_blocked(
    app_session_factory, seeded_tenants: SeededTenants
) -> None:
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
        visible_clients = s.execute(text("SELECT id FROM clients")).scalars().all()
        visible_firms = s.execute(text("SELECT DISTINCT firm_id FROM clients")).scalars().all()
        assert visible_firms == [seeded_tenants.firm_a_id]
        assert seeded_tenants.client_a_id in visible_clients
        assert seeded_tenants.client_b_id not in visible_clients

        # Attempt to read Firm B exception explicitly by UUID
        firm_b_exc = s.execute(
            text("SELECT id FROM exceptions WHERE id = :id"),
            {"id": seeded_tenants.exc_b_id},
        ).all()
        assert firm_b_exc == []

        # Attempt cross-tenant UPDATE against Firm B record
        res = s.execute(
            text("UPDATE exceptions SET title = 'Tampered' WHERE id = :id"),
            {"id": seeded_tenants.exc_b_id},
        )
        assert res.rowcount == 0

        # Attempt cross-tenant INSERT claiming Firm B's firm_id inside Firm A session
        with pytest.raises(ProgrammingError):
            s.execute(
                text(
                    """
                    INSERT INTO clients (firm_id, client_code, legal_name, functional_currency)
                    VALUES (:fb, 'EVIL-B', 'Spoofed Client', 'USD')
                    """
                ),
                {"fb": seeded_tenants.firm_b_id},
            )


def test_composite_fk_blocks_cross_tenant_relationship_even_with_rls_disabled(
    pg_cluster, seeded_tenants: SeededTenants
) -> None:
    """Defense-in-depth: even if RLS were bypassed, composite FKs reject cross-tenant links."""
    # Connect directly using postgres superuser to simulate an RLS bypass bug
    from sqlalchemy import create_engine

    super_url = f"postgresql+psycopg://postgres@127.0.0.1:{pg_cluster.port}/{pg_cluster.db_name}"
    eng = create_engine(super_url, future=True)
    try:
        with pytest.raises(IntegrityError):
            with eng.begin() as conn:
                conn.execute(
                    text(
                        """
                        INSERT INTO accounting_periods
                          (firm_id, client_id, period_code, period_name, start_date, end_date)
                        VALUES
                          (:firm_a, :client_b, '2027-01', 'Jan 2027', '2027-01-01', '2027-01-31')
                        """
                    ),
                    {
                        "firm_a": seeded_tenants.firm_a_id,
                        "client_b": seeded_tenants.client_b_id,
                    },
                )
    finally:
        eng.dispose()


def test_pooled_connection_does_not_leak_tenant_context(
    app_engine, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    # Step 1: Run a Firm A transaction using pooled session
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
        assert (
            s.execute(text("SELECT count(*) FROM clients")).scalar_one() >= 1
        )
        assert s.execute(text("SELECT DISTINCT firm_id FROM clients")).scalars().all() == [
            seeded_tenants.firm_a_id
        ]

    # Step 2: Borrow raw connection from the same pool without setting tenant context
    with app_engine.connect() as conn:
        guc_val = conn.execute(
            text("SELECT current_setting('app.current_firm_id', true)")
        ).scalar_one()
        assert guc_val in (None, "")
        assert conn.execute(text("SELECT count(*) FROM clients")).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM transactions")).scalar_one() == 0

    # Step 3: Run Firm B transaction on pool and confirm only Firm B is visible
    with tenant_session(app_session_factory, seeded_tenants.firm_b_id) as s:
        names = s.execute(text("SELECT legal_name FROM clients")).scalars().all()
        assert names == ["Beacon Logistics Inc."]
