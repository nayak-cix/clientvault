"""MC-01C tests: FX rate immutability, conversion direction, historical lookup, precision, scope chains, and RLS."""

from __future__ import annotations

import base64
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import AppSettings
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.db.models.accounting import ChartOfAccount, Client, FinancialAccount, Transaction
from app.db.session import tenant_session
from app.main import create_app
from app.schemas.fx import (
    FxConvertRequest,
    FxRateCreateRequest,
    FxScopeTranslationRequest,
    FxSnapshotCreateRequest,
)
from app.services.auth_service import AuthContext
from app.services.fx_service import FxConversionService
from tests.conftest import SeededTenants
from tests.test_phase3_auth_and_sessions import _create_verified_user
from tests.test_phase4_transactions_and_documents import ROLE_PARTNER, _login


def _make_app(app_engine):
    mfa_key = base64.urlsafe_b64encode(b"mc01c-fx-mfa-test-key-32-bytes00").decode("ascii")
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


def _admin_auth(seeded_tenants: SeededTenants, *, firm: str = "A") -> AuthContext:
    if firm == "A":
        return AuthContext(
            session_id=uuid.uuid4(),
            user_id=seeded_tenants.admin_user_a_id,
            email="admin@arbor.test",
            full_name="Admin A",
            user_status="active",
            email_verified=True,
            mfa_enabled=False,
            mfa_verified=True,
            mfa_pending=False,
            active_firm_id=seeded_tenants.firm_a_id,
            active_membership_id=seeded_tenants.admin_membership_a_id,
            active_role_code="firm_admin",
            permissions=frozenset(
                {"reconciliation:read", "reconciliation:run", "close:signoff", "users:manage"}
            ),
            csrf_token_hash="hash-a",
        )
    return AuthContext(
        session_id=uuid.uuid4(),
        user_id=seeded_tenants.admin_user_a_id,
        email="admin@birch.test",
        full_name="Admin B",
        user_status="active",
        email_verified=True,
        mfa_enabled=False,
        mfa_verified=True,
        mfa_pending=False,
        active_firm_id=seeded_tenants.firm_b_id,
        active_membership_id=seeded_tenants.admin_membership_b_id,
        active_role_code="firm_admin",
        permissions=frozenset(
            {"reconciliation:read", "reconciliation:run", "close:signoff", "users:manage"}
        ),
        csrf_token_hash="hash-b",
    )


def test_fx_tables_rls_and_service_conversions_and_provenance(
    migrator_engine, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    # 1. Verify ENABLE + FORCE ROW LEVEL SECURITY on FX tables
    with migrator_engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT relname, relrowsecurity, relforcerowsecurity
                FROM pg_class
                WHERE relnamespace = 'public'::regnamespace
                  AND relname IN ('fx_rates', 'fx_translation_snapshots')
                """
            )
        ).all()
        assert {r[0]: (r[1], r[2]) for r in rows} == {
            "fx_rates": (True, True),
            "fx_translation_snapshots": (True, True),
        }

    svc = FxConversionService(app_session_factory)
    auth_a = _admin_auth(seeded_tenants, firm="A")
    auth_b = _admin_auth(seeded_tenants, firm="B")

    t1 = datetime(2026, 10, 1, 9, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 10, 15, 9, 0, tzinfo=timezone.utc)
    t3 = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)

    # Register historical rates for Firm A: 1 USD = 0.92 EUR (t1) and 0.95 EUR (t3)
    r_usd_eur_t1, created = svc.register_rate(
        auth_a,
        FxRateCreateRequest(
            from_currency="USD",
            to_currency="EUR",
            exchange_rate=Decimal("0.92000000"),
            rate_source="ECB",
            rate_type="spot",
            effective_at=t1,
        ),
        idempotency_key="mc01c-rate-1",
    )
    assert created is True

    # Idempotent replay
    r_usd_eur_replay, created_replay = svc.register_rate(
        auth_a,
        FxRateCreateRequest(
            from_currency="USD",
            to_currency="EUR",
            exchange_rate=Decimal("0.92000000"),
            rate_source="ECB",
            rate_type="spot",
            effective_at=t1,
        ),
        idempotency_key="mc01c-rate-1",
    )
    assert created_replay is False
    assert r_usd_eur_replay.id == r_usd_eur_t1.id

    # Same timestamp/pair/source/type cannot be overwritten silently
    with pytest.raises(ConflictError):
        svc.register_rate(
            auth_a,
            FxRateCreateRequest(
                from_currency="USD",
                to_currency="EUR",
                exchange_rate=Decimal("0.99000000"),
                rate_source="ECB",
                rate_type="spot",
                effective_at=t1,
            ),
        )

    # Newer ECB rate at t3
    svc.register_rate(
        auth_a,
        FxRateCreateRequest(
            from_currency="USD",
            to_currency="EUR",
            exchange_rate=Decimal("0.95000000"),
            rate_source="ECB",
            rate_type="spot",
            effective_at=t3,
        ),
    )

    # Historical lookup at t2 must pick t1 rate (0.92), never future t3 (0.95)!
    conv_direct = svc.convert_amount(
        auth_a,
        FxConvertRequest(
            amount=Decimal("100.00"),
            from_currency="USD",
            to_currency="EUR",
            as_of=t2,
            rate_source="ECB",
            rate_type="spot",
        ),
    )
    assert conv_direct.converted_amount == Decimal("92.00")
    assert conv_direct.conversion_direction == "direct"
    assert conv_direct.fx_rate_id == r_usd_eur_t1.id

    # Inverse lookup: 92.00 EUR -> 100.00 USD using exact decimal inverse of 0.92
    conv_inverse = svc.convert_amount(
        auth_a,
        FxConvertRequest(
            amount=Decimal("92.00"),
            from_currency="EUR",
            to_currency="USD",
            as_of=t2,
            rate_source="ECB",
            rate_type="spot",
        ),
    )
    assert conv_inverse.converted_amount == Decimal("100.00")
    assert conv_inverse.conversion_direction == "inverse"
    assert conv_inverse.fx_rate_id == r_usd_eur_t1.id

    # Stale rate rejection: t2 - t1 = 14 days (336h) > max_age_hours=24
    with pytest.raises(ValidationError):
        svc.convert_amount(
            auth_a,
            FxConvertRequest(
                amount=Decimal("100.00"),
                from_currency="USD",
                to_currency="EUR",
                as_of=t2,
                rate_source="ECB",
                rate_type="spot",
                max_age_hours=24,
            ),
        )

    # Missing rate rejection (GBP -> INR)
    with pytest.raises(NotFoundError):
        svc.convert_amount(
            auth_a,
            FxConvertRequest(
                amount=Decimal("50.00"),
                from_currency="GBP",
                to_currency="INR",
                as_of=t2,
            ),
        )

    # Multiple rate sources must not be interchangeable
    svc.register_rate(
        auth_a,
        FxRateCreateRequest(
            from_currency="USD",
            to_currency="EUR",
            exchange_rate=Decimal("0.93500000"),
            rate_source="MANUAL_DESK",
            rate_type="closing",
            effective_at=t2,
        ),
    )
    with pytest.raises(ConflictError):
        svc.convert_amount(
            auth_a,
            FxConvertRequest(
                amount=Decimal("100.00"),
                from_currency="USD",
                to_currency="EUR",
                as_of=t2,
            ),
        )
    conv_manual = svc.convert_amount(
        auth_a,
        FxConvertRequest(
            amount=Decimal("100.00"),
            from_currency="USD",
            to_currency="EUR",
            as_of=t2,
            rate_source="MANUAL_DESK",
            rate_type="closing",
        ),
    )
    assert conv_manual.converted_amount == Decimal("93.50")

    # JPY (0dp) & KWD (3dp) precision rounding at target conversion boundary
    svc.register_rate(
        auth_a,
        FxRateCreateRequest(
            from_currency="USD",
            to_currency="JPY",
            exchange_rate=Decimal("150.12600000"),
            rate_source="FED_H10",
            rate_type="spot",
            effective_at=t2,
        ),
    )
    conv_jpy = svc.convert_amount(
        auth_a,
        FxConvertRequest(
            amount=Decimal("100.00"),
            from_currency="USD",
            to_currency="JPY",
            as_of=t2,
            rate_source="FED_H10",
            rate_type="spot",
        ),
    )
    assert conv_jpy.converted_amount == Decimal("15013")
    assert conv_jpy.target_minor_units == 0

    svc.register_rate(
        auth_a,
        FxRateCreateRequest(
            from_currency="USD",
            to_currency="KWD",
            exchange_rate=Decimal("0.30754000"),
            rate_source="CBK",
            rate_type="spot",
            effective_at=t2,
        ),
    )
    conv_kwd = svc.convert_amount(
        auth_a,
        FxConvertRequest(
            amount=Decimal("100.00"),
            from_currency="USD",
            to_currency="KWD",
            as_of=t2,
            rate_source="CBK",
            rate_type="spot",
        ),
    )
    assert conv_kwd.converted_amount == Decimal("30.754")
    assert conv_kwd.target_minor_units == 3

    # Tenant isolation: Firm B cannot see or convert with Firm A's rates
    b_rates, b_total = svc.list_rates(auth_b)
    assert b_total == 0 and b_rates == []
    with pytest.raises(NotFoundError):
        svc.convert_amount(
            auth_b,
            FxConvertRequest(
                amount=Decimal("100.00"),
                from_currency="USD",
                to_currency="EUR",
                as_of=t2,
                rate_source="ECB",
                rate_type="spot",
            ),
        )

    # Create a EUR transaction on Firm A Client A and test immutable snapshot + revaluation chain + scope chain
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
        coa = ChartOfAccount(
            firm_id=seeded_tenants.firm_a_id,
            client_id=seeded_tenants.client_a_id,
            account_code="1010-EUR",
            account_name="Euro Clearing",
            account_type="asset",
            normal_balance="debit",
            currency="EUR",
        )
        ts.add(coa)
        ts.flush()
        fa = FinancialAccount(
            firm_id=seeded_tenants.firm_a_id,
            client_id=seeded_tenants.client_a_id,
            gl_account_id=coa.id,
            account_kind="bank",
            account_name="Euro Bank",
            institution_name="EuroBank",
            currency="EUR",
        )
        ts.add(fa)
        ts.flush()
        tx = Transaction(
            firm_id=seeded_tenants.firm_a_id,
            client_id=seeded_tenants.client_a_id,
            period_id=seeded_tenants.period_a_id,
            financial_account_id=fa.id,
            source_system="bank_statement",
            external_transaction_ref="MC01C-EUR-TX-1",
            idempotency_key=f"mc01c-tx-{uuid.uuid4().hex}",
            transaction_date=t2.date(),
            posted_at=t2,
            direction="credit",
            amount=Decimal("92.00"),
            currency="EUR",
            description="Euro partner credit",
            counterparty_name="EU Partner",
            status="posted",
            raw_payload_hash="b" * 64,
        )
        ts.add(tx)
        ts.flush()
        tx_id = tx.id

    snap1, snap1_created = svc.create_snapshot(
        auth_a,
        FxSnapshotCreateRequest(
            source_object_type="transaction",
            source_object_id=tx_id,
            target_currency="USD",
            target_scope="firm_reporting",
            as_of=t2,
            rate_source="ECB",
            rate_type="spot",
            conversion_purpose="close_translation",
        ),
    )
    assert snap1_created is True
    assert snap1.original_amount == Decimal("92.0000")
    assert snap1.original_currency == "EUR"
    assert snap1.converted_amount == Decimal("100.00")

    # Duplicate non-revaluation rejected cleanly
    with pytest.raises(ConflictError):
        svc.create_snapshot(
            auth_a,
            FxSnapshotCreateRequest(
                source_object_type="transaction",
                source_object_id=tx_id,
                target_currency="USD",
                target_scope="firm_reporting",
                as_of=t3,
                rate_source="ECB",
                rate_type="spot",
            ),
        )

    # Revaluation appends new snapshot superseding snap1 without mutating tx or snap1
    snap2, _ = svc.create_snapshot(
        auth_a,
        FxSnapshotCreateRequest(
            source_object_type="transaction",
            source_object_id=tx_id,
            target_currency="USD",
            target_scope="firm_reporting",
            as_of=t3,
            rate_source="ECB",
            rate_type="spot",
            conversion_purpose="period_end_revaluation",
            is_revaluation=True,
            supersedes_snapshot_id=snap1.id,
        ),
    )
    assert snap2.supersedes_snapshot_id == snap1.id
    assert snap2.is_revaluation is True
    assert snap2.converted_amount == Decimal("96.84")

    # Verify DB immutability triggers block UPDATE/DELETE on fx_rates & fx_translation_snapshots
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
        with pytest.raises(DBAPIError):
            ts.execute(
                text("UPDATE fx_rates SET notes = 'tampered' WHERE id = :id"),
                {"id": r_usd_eur_t1.id},
            )
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
        with pytest.raises(DBAPIError):
            ts.execute(
                text(
                    "UPDATE fx_translation_snapshots SET converted_amount = 1 WHERE id = :id"
                ),
                {"id": snap1.id},
            )
    # Original posted tx remained EUR 92.00
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
        stored_tx = ts.get(Transaction, tx_id)
        assert stored_tx is not None
        assert stored_tx.currency == "EUR"
        assert stored_tx.amount == Decimal("92.0000")

    # Scope translation chain: EUR tx -> USD client/firm currency -> explicitly untranslated if missing
    # Set client A functional currency to GBP temporarily only in a new empty client to verify 2-leg chain!
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
        gbp_client = Client(
            firm_id=seeded_tenants.firm_a_id,
            client_code="MC01C-GBP",
            legal_name="London Subsidiary Ltd",
            functional_currency="GBP",
            status="active",
        )
        ts.add(gbp_client)
        ts.flush()
        gbp_client_id = gbp_client.id

    # Missing GBP rate -> explicitly untranslated, never fabricated
    untranslated = svc.translate_scope_chain(
        auth_a,
        FxScopeTranslationRequest(
            client_id=gbp_client_id,
            amount=Decimal("100.00"),
            transaction_currency="USD",
            as_of=t2,
            rate_source="ECB",
            rate_type="spot",
        ),
    )
    assert untranslated.status == "untranslated"
    assert untranslated.client_functional_amount is None

    # Register USD->GBP and GBP->INR (Firm A base_currency=INR) -> complete 2-leg chain
    svc.register_rate(
        auth_a,
        FxRateCreateRequest(
            from_currency="USD",
            to_currency="GBP",
            exchange_rate=Decimal("0.80000000"),
            rate_source="ECB",
            rate_type="spot",
            effective_at=t2,
        ),
    )
    svc.register_rate(
        auth_a,
        FxRateCreateRequest(
            from_currency="GBP",
            to_currency="INR",
            exchange_rate=Decimal("105.00000000"),
            rate_source="ECB",
            rate_type="spot",
            effective_at=t2,
        ),
    )
    translated_chain = svc.translate_scope_chain(
        auth_a,
        FxScopeTranslationRequest(
            client_id=gbp_client_id,
            amount=Decimal("100.00"),
            transaction_currency="USD",
            as_of=t2,
            rate_source="ECB",
            rate_type="spot",
        ),
    )
    assert translated_chain.status == "translated"
    assert translated_chain.client_functional_currency == "GBP"
    assert translated_chain.client_functional_amount == Decimal("80.00")
    assert translated_chain.firm_reporting_currency == "INR"
    assert translated_chain.firm_reporting_amount == Decimal("8400.00")
    assert len(translated_chain.legs) == 2


def test_fx_api_endpoints_roundtrip(
    app_engine, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    app = _make_app(app_engine)
    fx_email = f"mc01c-fx-{uuid.uuid4().hex[:6]}@firm-a.test"
    pw = "StrongMc01cPass!123"
    _create_verified_user(
        app_session_factory,
        email=fx_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PARTNER,
    )
    with TestClient(app) as client:
        headers_a = _login(
            client,
            email=fx_email,
            password=pw,
            firm_id=seeded_tenants.firm_a_id,
        )
        eff = "2026-12-01T00:00:00Z"
        r1 = client.post(
            "/api/v1/fx/rates",
            headers={**headers_a, "Idempotency-Key": "fx-api-rate-1"},
            json={
                "from_currency": "GBP",
                "to_currency": "USD",
                "exchange_rate": "1.25000000",
                "rate_source": "BOE",
                "rate_type": "spot",
                "effective_at": eff,
            },
        )
        assert r1.status_code == 201, r1.text
        conv = client.post(
            "/api/v1/fx/convert",
            headers=headers_a,
            json={
                "amount": "200.00",
                "from_currency": "GBP",
                "to_currency": "USD",
                "as_of": "2026-12-02T00:00:00Z",
                "rate_source": "BOE",
                "rate_type": "spot",
            },
        )
        assert conv.status_code == 200, conv.text
        assert Decimal(conv.json()["data"]["converted_amount"]) == Decimal("250.00")
