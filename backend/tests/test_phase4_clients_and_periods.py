"""Phase 4 tests for Domain A (Client Management) and Domain B (Financial Periods)."""

from __future__ import annotations

import base64
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text

from app.core.config import AppSettings
from app.db.models.governance import SystemConfiguration
from app.db.session import tenant_session
from app.main import create_app
from tests.test_phase3_auth_and_sessions import _create_verified_user

ROLE_FIRM_ADMIN = uuid.UUID("10000000-0000-4000-8000-000000000001")
ROLE_PARTNER = uuid.UUID("10000000-0000-4000-8000-000000000002")
ROLE_SENIOR = uuid.UUID("10000000-0000-4000-8000-000000000003")
ROLE_PREPARER = uuid.UUID("10000000-0000-4000-8000-000000000004")
ROLE_AUDITOR = uuid.UUID("10000000-0000-4000-8000-000000000005")


def _make_app(app_engine):
    mfa_key = base64.urlsafe_b64encode(b"phase4-mfa-test-key-32-bytes-000").decode("ascii")
    settings = AppSettings(
        env="test",
        database_url=SecretStr(app_engine.url.render_as_string(hide_password=False)),
        argon2_time_cost=1,
        argon2_memory_cost_kib=16384,
        argon2_parallelism=1,
        session_cookie_secure=False,
        mfa_encryption_key=SecretStr(mfa_key),
    )
    return create_app(settings, engine_override=app_engine)


def _login(
    client: TestClient, *, email: str, password: str, firm_id: uuid.UUID
) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 200, resp.text
    csrf = resp.json()["data"]["csrf_token"]
    ctx_resp = client.post(
        "/api/v1/auth/firm-context",
        headers={"X-CSRF-Token": csrf},
        json={"firm_id": str(firm_id)},
    )
    assert ctx_resp.status_code == 200, ctx_resp.text
    return {"X-CSRF-Token": ctx_resp.json()["data"]["csrf_token"]}


def test_client_management_lifecycle_idempotency_and_rbac(
    app_engine, app_session_factory, seeded_tenants
):
    app = _make_app(app_engine)
    admin_email = f"p4-admin-a-{uuid.uuid4().hex[:6]}@firm-a.test"
    auditor_email = f"p4-auditor-a-{uuid.uuid4().hex[:6]}@firm-a.test"
    admin_b_email = f"p4-admin-b-{uuid.uuid4().hex[:6]}@firm-b.test"
    pw = "StrongPhase4Pass!123"

    _create_verified_user(
        app_session_factory,
        email=admin_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_FIRM_ADMIN,
    )
    _create_verified_user(
        app_session_factory,
        email=auditor_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_AUDITOR,
    )
    _create_verified_user(
        app_session_factory,
        email=admin_b_email,
        password=pw,
        firm_id=seeded_tenants.firm_b_id,
        role_id=ROLE_FIRM_ADMIN,
    )

    with TestClient(app) as admin_cli, TestClient(app) as auditor_cli, TestClient(app) as firm_b_cli:
        admin_hdrs = _login(
            admin_cli, email=admin_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )
        auditor_hdrs = _login(
            auditor_cli, email=auditor_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )
        firm_b_hdrs = _login(
            firm_b_cli, email=admin_b_email, password=pw, firm_id=seeded_tenants.firm_b_id
        )

        # Auditor denied create (requires users:manage or close:signoff)
        denied = auditor_cli.post(
            "/api/v1/clients",
            headers=auditor_hdrs,
            json={
                "client_code": "DENIED01",
                "legal_name": "Denied Client LLC",
                "functional_currency": "USD",
            },
        )
        assert denied.status_code == 403

        # Invalid input rejected (bad currency + extra field)
        bad_curr = admin_cli.post(
            "/api/v1/clients",
            headers=admin_hdrs,
            json={
                "client_code": "BADCURR",
                "legal_name": "Bad Currency Corp",
                "functional_currency": "usd",
            },
        )
        assert bad_curr.status_code == 422

        # Idempotent client creation
        idem_key = f"client-create-{uuid.uuid4().hex}"
        payload = {
            "client_code": f"C-{uuid.uuid4().hex[:6]}",
            "legal_name": "Northwind Trading Corp",
            "sector": "Manufacturing",
            "functional_currency": "USD",
            "status": "active",
        }
        created = admin_cli.post(
            "/api/v1/clients",
            headers={**admin_hdrs, "Idempotency-Key": idem_key},
            json=payload,
        )
        assert created.status_code == 201, created.text
        client_id = created.json()["data"]["id"]
        assert created.json()["meta"]["idempotent_replay"] is False

        replay = admin_cli.post(
            "/api/v1/clients",
            headers={**admin_hdrs, "Idempotency-Key": idem_key},
            json=payload,
        )
        assert replay.status_code == 200
        assert replay.json()["data"]["id"] == client_id
        assert replay.json()["meta"]["idempotent_replay"] is True

        conflict = admin_cli.post(
            "/api/v1/clients",
            headers={**admin_hdrs, "Idempotency-Key": idem_key},
            json={**payload, "legal_name": "Mutated Corp Name"},
        )
        assert conflict.status_code == 409

        # Auditor can read and inspect operational status within Firm A
        read_resp = auditor_cli.get(f"/api/v1/clients/{client_id}")
        assert read_resp.status_code == 200
        status_resp = auditor_cli.get(f"/api/v1/clients/{client_id}/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["data"]["client_id"] == client_id

        # Firm B admin cannot read, update, archive, or inspect operational status of Firm A client
        assert firm_b_cli.get(f"/api/v1/clients/{client_id}").status_code == 404
        assert (
            firm_b_cli.patch(
                f"/api/v1/clients/{client_id}",
                headers=firm_b_hdrs,
                json={"sector": "Retail"},
            ).status_code
            == 404
        )
        assert (
            firm_b_cli.post(
                f"/api/v1/clients/{client_id}/archive",
                headers=firm_b_hdrs,
            ).status_code
            == 404
        )

        # Update + archive lifecycle
        updated = admin_cli.patch(
            f"/api/v1/clients/{client_id}",
            headers=admin_hdrs,
            json={"legal_name": "Northwind Holdings Corp", "sector": "Logistics"},
        )
        assert updated.status_code == 200
        assert updated.json()["data"]["legal_name"] == "Northwind Holdings Corp"

        archived = admin_cli.post(
            f"/api/v1/clients/{client_id}/archive",
            headers=admin_hdrs,
        )
        assert archived.status_code == 200
        assert archived.json()["data"]["status"] == "archived"

        # Archived client refuses further metadata mutation
        after_archive = admin_cli.patch(
            f"/api/v1/clients/{client_id}",
            headers=admin_hdrs,
            json={"sector": "Finance"},
        )
        assert after_archive.status_code == 409

        # Audit events recorded under tenant isolation
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
            actions = ts.execute(
                text(
                    "SELECT action FROM audit_events "
                    "WHERE firm_id = :fid AND entity_id = :eid ORDER BY occurred_at ASC"
                ),
                {"fid": str(seeded_tenants.firm_a_id), "eid": client_id},
            ).scalars().all()
            assert "client.created" in actions
            assert "client.updated" in actions
            assert "client.archived" in actions


def test_period_lifecycle_overlap_protection_concurrency_and_rbac(
    app_engine, app_session_factory, seeded_tenants
):
    app = _make_app(app_engine)
    partner_email = f"p4-partner-{uuid.uuid4().hex[:6]}@firm-a.test"
    senior_email = f"p4-senior-{uuid.uuid4().hex[:6]}@firm-a.test"
    preparer_email = f"p4-prep-{uuid.uuid4().hex[:6]}@firm-a.test"
    firm_b_email = f"p4-b-partner-{uuid.uuid4().hex[:6]}@firm-b.test"
    pw = "StrongPhase4Pass!123"

    _create_verified_user(
        app_session_factory,
        email=partner_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PARTNER,
    )
    _create_verified_user(
        app_session_factory,
        email=senior_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_SENIOR,
    )
    _create_verified_user(
        app_session_factory,
        email=preparer_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PREPARER,
    )
    _create_verified_user(
        app_session_factory,
        email=firm_b_email,
        password=pw,
        firm_id=seeded_tenants.firm_b_id,
        role_id=ROLE_PARTNER,
    )

    with (
        TestClient(app) as partner_cli,
        TestClient(app) as senior_cli,
        TestClient(app) as prep_cli,
        TestClient(app) as firm_b_cli,
    ):
        partner_hdrs = _login(
            partner_cli, email=partner_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )
        senior_hdrs = _login(
            senior_cli, email=senior_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )
        prep_hdrs = _login(
            prep_cli, email=preparer_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )
        _login(firm_b_cli, email=firm_b_email, password=pw, firm_id=seeded_tenants.firm_b_id)

        # Create dedicated client for isolated period tests
        c_resp = partner_cli.post(
            "/api/v1/clients",
            headers=partner_hdrs,
            json={
                "client_code": f"PCLIENT-{uuid.uuid4().hex[:6]}",
                "legal_name": "Period Test Client",
                "functional_currency": "USD",
            },
        )
        assert c_resp.status_code == 201
        client_id = c_resp.json()["data"]["id"]

        # Preparer lacks reconciliation:run
        assert (
            prep_cli.post(
                "/api/v1/periods",
                headers=prep_hdrs,
                json={
                    "client_id": client_id,
                    "period_code": "2026-Q1",
                    "period_name": "Q1 2026",
                    "start_date": "2026-01-01",
                    "end_date": "2026-03-31",
                },
            ).status_code
            == 403
        )

        # Invalid date range (end < start)
        bad_dates = senior_cli.post(
            "/api/v1/periods",
            headers=senior_hdrs,
            json={
                "client_id": client_id,
                "period_code": "2026-BAD",
                "period_name": "Invalid Range",
                "start_date": "2026-05-01",
                "end_date": "2026-04-30",
            },
        )
        assert bad_dates.status_code == 422

        # Valid creation
        p1 = senior_cli.post(
            "/api/v1/periods",
            headers=senior_hdrs,
            json={
                "client_id": client_id,
                "period_code": "2026-01",
                "period_name": "Jan 2026",
                "start_date": "2026-01-01",
                "end_date": "2026-01-31",
            },
        )
        assert p1.status_code == 201, p1.text
        period_id = p1.json()["data"]["id"]
        v1 = p1.json()["data"]["version"]

        # Overlapping period blocked by default configuration
        overlap_resp = senior_cli.post(
            "/api/v1/periods",
            headers=senior_hdrs,
            json={
                "client_id": client_id,
                "period_code": "2026-01-ALT",
                "period_name": "Jan Overlap",
                "start_date": "2026-01-15",
                "end_date": "2026-02-15",
            },
        )
        assert overlap_resp.status_code == 409

        # Cross-firm read denied via RLS
        assert firm_b_cli.get(f"/api/v1/periods/{period_id}").status_code == 404

        # Progress update + optimistic lock conflict check
        upd = senior_cli.patch(
            f"/api/v1/periods/{period_id}",
            headers=senior_hdrs,
            json={"close_status": "in_review", "close_progress_pct": "85.00", "version": v1},
        )
        assert upd.status_code == 200
        v2 = upd.json()["data"]["version"]
        assert v2 == v1 + 1

        stale = senior_cli.patch(
            f"/api/v1/periods/{period_id}",
            headers=senior_hdrs,
            json={"period_name": "Stale Edit", "version": v1},
        )
        assert stale.status_code == 409

        # Senior lacks close:signoff -> cannot close or reopen
        assert (
            senior_cli.post(
                f"/api/v1/periods/{period_id}/close",
                headers=senior_hdrs,
                json={"version": v2},
            ).status_code
            == 403
        )

        # Partner closes period
        closed = partner_cli.post(
            f"/api/v1/periods/{period_id}/close",
            headers=partner_hdrs,
            json={"version": v2, "close_progress_pct": "100.00"},
        )
        assert closed.status_code == 200, closed.text
        assert closed.json()["data"]["close_status"] == "closed"
        v3 = closed.json()["data"]["version"]

        # Closed period cannot be modified via PATCH
        assert (
            senior_cli.patch(
                f"/api/v1/periods/{period_id}",
                headers=senior_hdrs,
                json={"period_name": "After Close", "version": v3},
            ).status_code
            == 409
        )

        # Senior cannot reopen; partner reopens with audit reason
        assert (
            senior_cli.post(
                f"/api/v1/periods/{period_id}/reopen",
                headers=senior_hdrs,
                json={"version": v3, "reopened_reason": "Unauthorized attempt"},
            ).status_code
            == 403
        )
        reopened = partner_cli.post(
            f"/api/v1/periods/{period_id}/reopen",
            headers=partner_hdrs,
            json={"version": v3, "reopened_reason": "Late bank fee adjustment discovered"},
        )
        assert reopened.status_code == 200
        assert reopened.json()["data"]["close_status"] == "reopened"

        # Concurrent overlapping creation race: create two clients simultaneously -> one succeeds, one fails 409
        def _race_create(code_suffix: str) -> int:
            with TestClient(app) as cli:
                hdrs = _login(
                    cli, email=senior_email, password=pw, firm_id=seeded_tenants.firm_a_id
                )
                r = cli.post(
                    "/api/v1/periods",
                    headers=hdrs,
                    json={
                        "client_id": client_id,
                        "period_code": f"2026-03-{code_suffix}",
                        "period_name": f"Mar 2026 {code_suffix}",
                        "start_date": "2026-03-01",
                        "end_date": "2026-03-31",
                    },
                )
                return r.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_race_create, "A")
            f2 = pool.submit(_race_create, "B")
            statuses = sorted([f1.result(), f2.result()])
        assert statuses == [201, 409]

        # When firm explicitly configures allow_overlapping_periods=True, overlaps are permitted
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
            ts.add(
                SystemConfiguration(
                    firm_id=seeded_tenants.firm_a_id,
                    config_key="accounting.allow_overlapping_periods",
                    config_value={"allow": True},
                )
            )
            ts.flush()
        try:
            allowed_overlap = senior_cli.post(
                "/api/v1/periods",
                headers=senior_hdrs,
                json={
                    "client_id": client_id,
                    "period_code": "2026-03-OPT",
                    "period_name": "Mar Adjustment Period",
                    "start_date": str(date(2026, 3, 15)),
                    "end_date": str(date(2026, 3, 31)),
                },
            )
            assert allowed_overlap.status_code == 201
        finally:
            with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
                ts.execute(
                    text(
                        "UPDATE system_configurations "
                        "SET config_value = '{\"allow\": false}'::jsonb "
                        "WHERE firm_id = :fid AND config_key = 'accounting.allow_overlapping_periods'"
                    ),
                    {"fid": str(seeded_tenants.firm_a_id)},
                )


def test_phase4_idempotency_table_rls_and_cross_firm_isolation(
    migrator_engine, app_session_factory, seeded_tenants
):
    with migrator_engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT relrowsecurity, relforcerowsecurity "
                "FROM pg_class WHERE relname = 'idempotency_records' "
                "AND relnamespace = 'public'::regnamespace"
            )
        ).one()
        assert tuple(row) == (True, True)

    shared_key = f"shared-rls-idem-{uuid.uuid4().hex}"
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
        ts.execute(
            text(
                "INSERT INTO idempotency_records "
                "(firm_id, operation, idempotency_key, request_hash, resource_type, resource_id, status_code, response_payload, expires_at) "
                "VALUES (:fid, 'clients.create', :key, :rhash, 'client', :rid, 201, '{}'::jsonb, timezone('UTC', now()) + interval '1 day')"
            ),
            {
                "fid": str(seeded_tenants.firm_a_id),
                "key": shared_key,
                "rhash": "a" * 64,
                "rid": str(uuid.uuid4()),
            },
        )

    # Firm B session sees 0 rows for Firm A's key AND can insert the exact same key under its own firm scope
    with tenant_session(app_session_factory, seeded_tenants.firm_b_id) as ts:
        visible = ts.execute(
            text("SELECT count(*) FROM idempotency_records WHERE idempotency_key = :key"),
            {"key": shared_key},
        ).scalar_one()
        assert visible == 0

        ts.execute(
            text(
                "INSERT INTO idempotency_records "
                "(firm_id, operation, idempotency_key, request_hash, resource_type, resource_id, status_code, response_payload, expires_at) "
                "VALUES (:fid, 'clients.create', :key, :rhash, 'client', :rid, 201, '{}'::jsonb, timezone('UTC', now()) + interval '1 day')"
            ),
            {
                "fid": str(seeded_tenants.firm_b_id),
                "key": shared_key,
                "rhash": "b" * 64,
                "rid": str(uuid.uuid4()),
            },
        )
