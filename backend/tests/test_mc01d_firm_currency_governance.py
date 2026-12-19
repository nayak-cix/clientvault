"""MC-01D tests: Firm base currency retrieval, RBAC governance, policy guard, audit log, and historical preservation."""

from __future__ import annotations

import base64
import uuid
from decimal import Decimal

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import AppSettings
from app.db.models.accounting import Transaction
from app.db.models.governance import AuditEvent
from app.db.models.tenant import Firm
from app.db.session import tenant_session
from app.main import create_app
from tests.conftest import SeededTenants
from tests.test_phase3_auth_and_sessions import _create_verified_user
from tests.test_phase4_transactions_and_documents import ROLE_PARTNER, ROLE_SENIOR, _login

ROLE_ADMIN = uuid.UUID("10000000-0000-4000-8000-000000000001")


def _make_app(app_engine):
    mfa_key = base64.urlsafe_b64encode(b"mc01d-firm-mfa-test-key-32byte00").decode("ascii")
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


def test_firm_currency_governance_rbac_policy_audit_and_historical_preservation(
    app_engine, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    app = _make_app(app_engine)
    admin_b_email = f"mc01d-admin-b-{uuid.uuid4().hex[:6]}@firm-b.test"
    senior_b_email = f"mc01d-senior-b-{uuid.uuid4().hex[:6]}@firm-b.test"
    admin_a_email = f"mc01d-admin-a-{uuid.uuid4().hex[:6]}@firm-a.test"
    pw = "StrongMc01dPass!123"

    _create_verified_user(
        app_session_factory,
        email=admin_b_email,
        password=pw,
        firm_id=seeded_tenants.firm_b_id,
        role_id=ROLE_ADMIN,
    )
    _create_verified_user(
        app_session_factory,
        email=senior_b_email,
        password=pw,
        firm_id=seeded_tenants.firm_b_id,
        role_id=ROLE_SENIOR,
    )
    _create_verified_user(
        app_session_factory,
        email=admin_a_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_ADMIN,
    )

    with tenant_session(app_session_factory, seeded_tenants.firm_b_id) as ts:
        orig_firm_b_currency = ts.get(Firm, seeded_tenants.firm_b_id).base_currency  # type: ignore[union-attr]
        tx_b_orig = ts.get(Transaction, seeded_tenants.tx_b_id)
        assert tx_b_orig is not None
        tx_b_orig_currency = tx_b_orig.currency
        tx_b_orig_amount = tx_b_orig.amount

    with (
        TestClient(app) as admin_b_cli,
        TestClient(app) as senior_b_cli,
        TestClient(app) as admin_a_cli,
    ):
        headers_admin_b = _login(
            admin_b_cli, email=admin_b_email, password=pw, firm_id=seeded_tenants.firm_b_id
        )
        headers_senior_b = _login(
            senior_b_cli, email=senior_b_email, password=pw, firm_id=seeded_tenants.firm_b_id
        )
        headers_admin_a = _login(
            admin_a_cli, email=admin_a_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )

        # 1. Read firm settings succeeds cleanly
        get_resp = admin_b_cli.get("/api/v1/firm/settings", headers=headers_admin_b)
        assert get_resp.status_code == 200, get_resp.text
        body = get_resp.json()["data"]
        assert body["firm_id"] == str(seeded_tenants.firm_b_id)
        assert body["base_currency"] == orig_firm_b_currency
        assert body["has_existing_clients"] is True

        # 2. Senior accountant lacks 'users:manage' -> 403 Forbidden
        denied = senior_b_cli.patch(
            "/api/v1/firm/settings/base-currency",
            headers=headers_senior_b,
            json={
                "base_currency": "USD",
                "change_reason": "Switching reporting currency to US Dollar",
                "confirm_existing_financial_records": True,
            },
        )
        assert denied.status_code == 403, denied.text

        # 3. Invalid or deprecated currencies rejected cleanly (422)
        for bad_cur in ("DEM", "XXX", "usd", "US1"):
            bad = admin_b_cli.patch(
                "/api/v1/firm/settings/base-currency",
                headers=headers_admin_b,
                json={
                    "base_currency": bad_cur,
                    "change_reason": "Invalid currency test case",
                    "confirm_existing_financial_records": True,
                },
            )
            assert bad.status_code == 422, f"{bad_cur} returned {bad.status_code}: {bad.text}"

        # 4. Firm B has seeded posted transaction tx_b_id -> requires explicit confirmation!
        if body["has_posted_transactions"]:
            policy_block = admin_b_cli.patch(
                "/api/v1/firm/settings/base-currency",
                headers=headers_admin_b,
                json={
                    "base_currency": "KWD",
                    "change_reason": "Trying without confirming historical records",
                    "confirm_existing_financial_records": False,
                },
            )
            assert policy_block.status_code == 403, policy_block.text

        # 5. Authorized change to KWD (3-decimal ISO currency)
        upd = admin_b_cli.patch(
            "/api/v1/firm/settings/base-currency",
            headers={**headers_admin_b, "Idempotency-Key": "mc01d-firm-b-kwd"},
            json={
                "base_currency": "KWD",
                "change_reason": "Regional headquarters transition to Kuwaiti Dinar reporting",
                "confirm_existing_financial_records": True,
            },
        )
        assert upd.status_code == 200, upd.text
        upd_data = upd.json()["data"]
        assert upd_data["previous_base_currency"] == orig_firm_b_currency
        assert upd_data["new_base_currency"] == "KWD"
        assert upd_data["settings"]["currency_minor_units"] == 3
        assert upd_data["historical_records_preserved"] is True

        # Idempotent replay
        replay = admin_b_cli.patch(
            "/api/v1/firm/settings/base-currency",
            headers={**headers_admin_b, "Idempotency-Key": "mc01d-firm-b-kwd"},
            json={
                "base_currency": "KWD",
                "change_reason": "Regional headquarters transition to Kuwaiti Dinar reporting",
                "confirm_existing_financial_records": True,
            },
        )
        assert replay.status_code == 200
        assert replay.json()["meta"]["idempotent_replay"] is True

        # 6. Firm A remains isolated in its own base_currency
        firm_a_settings = admin_a_cli.get("/api/v1/firm/settings", headers=headers_admin_a)
        assert firm_a_settings.status_code == 200
        assert firm_a_settings.json()["data"]["firm_id"] == str(seeded_tenants.firm_a_id)
        assert firm_a_settings.json()["data"]["base_currency"] != "KWD"

    # 7. Verify immutable audit log + historical transaction currency/amount untouched
    with tenant_session(app_session_factory, seeded_tenants.firm_b_id) as ts:
        tx_b_after = ts.get(Transaction, seeded_tenants.tx_b_id)
        assert tx_b_after is not None
        assert tx_b_after.currency == tx_b_orig_currency
        assert tx_b_after.amount == Decimal(tx_b_orig_amount)

        audit = ts.execute(
            select(AuditEvent)
            .where(
                AuditEvent.firm_id == seeded_tenants.firm_b_id,
                AuditEvent.action == "firm.base_currency_updated",
            )
            .order_by(AuditEvent.occurred_at.desc())
        ).scalars().first()
        assert audit is not None
        assert audit.new_state_ref["base_currency"] == "KWD"
