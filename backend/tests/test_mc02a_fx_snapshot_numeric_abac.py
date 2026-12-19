"""MC-02A tests: Snapshot concurrency & linear chains, numeric overflow/underflow bounds, and client ABAC."""

from __future__ import annotations

import base64
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.core.config import AppSettings
from app.core.currencies import MAX_STORAGE_DECIMAL
from app.db.models.accounting import ChartOfAccount, Client, FinancialAccount, Transaction
from app.db.models.fx import FxTranslationSnapshot
from app.db.models.rag import ClientAccessGrant
from app.db.session import tenant_session
from app.main import create_app
from tests.conftest import SeededTenants
from tests.test_phase3_auth_and_sessions import _create_verified_user
from tests.test_phase4_transactions_and_documents import ROLE_PARTNER, ROLE_SENIOR, _login

ROLE_ADMIN = uuid.UUID("10000000-0000-4000-8000-000000000001")


def _make_app(app_engine):
    mfa_key = base64.urlsafe_b64encode(b"mc02a-fx-mfa-test-key-32byte0000").decode("ascii")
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


def test_mc02a_snapshot_concurrency_and_linear_revaluation_chains(
    app_engine, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    app = _make_app(app_engine)
    admin_email = f"mc02a-conc-{uuid.uuid4().hex[:6]}@firm-a.test"
    pw = "StrongMc02aPass!123"
    _create_verified_user(
        app_session_factory,
        email=admin_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_ADMIN,
    )

    t1 = datetime(2026, 11, 10, 10, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
        coa = ChartOfAccount(
            firm_id=seeded_tenants.firm_a_id,
            client_id=seeded_tenants.client_a_id,
            account_code=f"1090-{uuid.uuid4().hex[:4]}",
            account_name="MC02A EUR Bank GL",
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
            account_name="MC02A EUR Operating",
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
            external_transaction_ref=f"MC02A-TX-{uuid.uuid4().hex[:8]}",
            idempotency_key=f"mc02a-tx-{uuid.uuid4().hex}",
            transaction_date=t1.date(),
            posted_at=t1,
            direction="credit",
            amount=Decimal("250.00"),
            currency="EUR",
            description="MC02A concurrent FX snapshot test tx",
            status="posted",
            raw_payload_hash="e" * 64,
        )
        ts.add(tx)
        ts.flush()
        tx_id = tx.id

    with TestClient(app) as setup_cli:
        hdrs = _login(setup_cli, email=admin_email, password=pw, firm_id=seeded_tenants.firm_a_id)
        for idx, (eff, rate) in enumerate([(t1, "1.10000000"), (t2, "1.12000000")], start=1):
            r = setup_cli.post(
                "/api/v1/fx/rates",
                headers={**hdrs, "Idempotency-Key": f"mc02a-rate-{uuid.uuid4().hex}"},
                json={
                    "from_currency": "EUR",
                    "to_currency": "USD",
                    "exchange_rate": rate,
                    "rate_source": f"MC02A_ECB_{tx_id.hex[:6]}",
                    "rate_type": "spot",
                    "effective_at": eff.isoformat(),
                },
            )
            assert r.status_code == 201, r.text
        rate_src = f"MC02A_ECB_{tx_id.hex[:6]}"

    # 1. Parallel initial snapshot creation with DISTINCT idempotency keys -> exactly one 201, one 409
    def _create_initial(idem: str) -> tuple[int, dict]:
        with TestClient(app) as c:
            h = _login(c, email=admin_email, password=pw, firm_id=seeded_tenants.firm_a_id)
            resp = c.post(
                "/api/v1/fx/snapshots",
                headers={**h, "Idempotency-Key": idem},
                json={
                    "source_object_type": "transaction",
                    "source_object_id": str(tx_id),
                    "target_currency": "USD",
                    "target_scope": "firm_reporting",
                    "as_of": t1.isoformat(),
                    "rate_source": rate_src,
                    "rate_type": "spot",
                },
            )
            return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_create_initial, f"mc02a-init-1-{uuid.uuid4().hex[:6]}")
        f2 = pool.submit(_create_initial, f"mc02a-init-2-{uuid.uuid4().hex[:6]}")
        res1, res2 = f1.result(), f2.result()

    statuses = sorted([res1[0], res2[0]])
    assert statuses == [201, 409], f"Expected [201, 409], got {(res1, res2)}"
    snap1_id = res1[1]["data"]["id"] if res1[0] == 201 else res2[1]["data"]["id"]

    # 2. Verify idempotent retry with same Idempotency-Key succeeds cleanly without duplication
    same_idem = f"mc02a-idem-same-{uuid.uuid4().hex[:6]}"
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
        # Also create second transaction in CAD-style or test ad_hoc scope on same tx with same Idempotency-Key concurrently
        pass

    def _create_ad_hoc_same_key() -> tuple[int, dict]:
        with TestClient(app) as c:
            h = _login(c, email=admin_email, password=pw, firm_id=seeded_tenants.firm_a_id)
            resp = c.post(
                "/api/v1/fx/snapshots",
                headers={**h, "Idempotency-Key": same_idem},
                json={
                    "source_object_type": "transaction",
                    "source_object_id": str(tx_id),
                    "target_currency": "USD",
                    "target_scope": "ad_hoc",
                    "as_of": t1.isoformat(),
                    "rate_source": rate_src,
                    "rate_type": "spot",
                },
            )
            return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        a1 = pool.submit(_create_ad_hoc_same_key)
        a2 = pool.submit(_create_ad_hoc_same_key)
        r_a1, r_a2 = a1.result(), a2.result()

    assert sorted([r_a1[0], r_a2[0]]) == [200, 201], (r_a1, r_a2)
    assert r_a1[1]["data"]["id"] == r_a2[1]["data"]["id"]

    # 3. Parallel revaluation against the SAME supersedes_snapshot_id -> exactly one 201, one 409 (no branching!)
    def _create_reval(idem: str) -> tuple[int, dict]:
        with TestClient(app) as c:
            h = _login(c, email=admin_email, password=pw, firm_id=seeded_tenants.firm_a_id)
            resp = c.post(
                "/api/v1/fx/snapshots",
                headers={**h, "Idempotency-Key": idem},
                json={
                    "source_object_type": "transaction",
                    "source_object_id": str(tx_id),
                    "target_currency": "USD",
                    "target_scope": "firm_reporting",
                    "as_of": t2.isoformat(),
                    "rate_source": rate_src,
                    "rate_type": "spot",
                    "conversion_purpose": "period_end_revaluation",
                    "is_revaluation": True,
                    "supersedes_snapshot_id": snap1_id,
                },
            )
            return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        v1 = pool.submit(_create_reval, f"mc02a-reval-1-{uuid.uuid4().hex[:6]}")
        v2 = pool.submit(_create_reval, f"mc02a-reval-2-{uuid.uuid4().hex[:6]}")
        rv1, rv2 = v1.result(), v2.result()

    assert sorted([rv1[0], rv2[0]]) == [201, 409], (rv1, rv2)

    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
        init_count = int(
            ts.execute(
                select(func.count(FxTranslationSnapshot.id)).where(
                    FxTranslationSnapshot.firm_id == seeded_tenants.firm_a_id,
                    FxTranslationSnapshot.source_object_id == tx_id,
                    FxTranslationSnapshot.target_scope == "firm_reporting",
                    FxTranslationSnapshot.is_revaluation.is_(False),
                )
            ).scalar_one()
        )
        succ_count = int(
            ts.execute(
                select(func.count(FxTranslationSnapshot.id)).where(
                    FxTranslationSnapshot.firm_id == seeded_tenants.firm_a_id,
                    FxTranslationSnapshot.supersedes_snapshot_id == uuid.UUID(snap1_id),
                )
            ).scalar_one()
        )
        assert init_count == 1
        assert succ_count == 1

        # Verify raw DB check constraint blocks is_revaluation=true with NULL supersedes_snapshot_id
        with pytest.raises(IntegrityError):
            ts.execute(
                text(
                    """
                    INSERT INTO fx_translation_snapshots (
                        firm_id, client_id, source_object_type, source_object_id,
                        original_amount, original_currency, target_currency, target_scope,
                        fx_rate_id, applied_rate, conversion_direction, rate_source, rate_type,
                        rate_effective_at, converted_amount, conversion_purpose, is_revaluation,
                        supersedes_snapshot_id, created_by_membership_id
                    ) SELECT
                        firm_id, client_id, source_object_type, source_object_id,
                        original_amount, original_currency, target_currency, target_scope,
                        fx_rate_id, applied_rate, conversion_direction, rate_source, rate_type,
                        rate_effective_at, converted_amount, 'bad_raw', true,
                        NULL, created_by_membership_id
                    FROM fx_translation_snapshots WHERE id = :sid
                    """
                ),
                {"sid": uuid.UUID(snap1_id)},
            )


def test_mc02a_numeric_safety_overflow_underflow_negative_and_zero(
    app_engine, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    app = _make_app(app_engine)
    admin_email = f"mc02a-num-{uuid.uuid4().hex[:6]}@firm-a.test"
    pw = "StrongMc02aNum!123"
    _create_verified_user(
        app_session_factory,
        email=admin_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_ADMIN,
    )

    eff = "2026-12-01T00:00:00Z"
    as_of = "2026-12-02T00:00:00Z"
    with TestClient(app) as client:
        hdrs = _login(client, email=admin_email, password=pw, firm_id=seeded_tenants.firm_a_id)

        # 1. Inverse rate underflow: 1 USD = 10,000,000,000,000.00 IDR (<1e-12 when inverted)
        r_huge = client.post(
            "/api/v1/fx/rates",
            headers={**hdrs, "Idempotency-Key": f"mc02a-huge-{uuid.uuid4().hex}"},
            json={
                "from_currency": "USD",
                "to_currency": "CLP",
                "exchange_rate": "10000000000000.00000000",
                "rate_source": "MC02A_EXTREME",
                "rate_type": "spot",
                "effective_at": eff,
            },
        )
        assert r_huge.status_code == 201, r_huge.text

        underflow = client.post(
            "/api/v1/fx/convert",
            headers=hdrs,
            json={
                "amount": "100",
                "from_currency": "CLP",
                "to_currency": "USD",
                "as_of": as_of,
                "rate_source": "MC02A_EXTREME",
                "rate_type": "spot",
            },
        )
        assert underflow.status_code == 422, underflow.text
        assert "underflows" in underflow.json()["error"]["message"].lower()

        # 2. Conversion overflow against NUMERIC(18, 4): 99999999999999.00 USD * 150.00 JPY -> > MAX_STORAGE_DECIMAL
        r_jpy = client.post(
            "/api/v1/fx/rates",
            headers={**hdrs, "Idempotency-Key": f"mc02a-jpy-{uuid.uuid4().hex}"},
            json={
                "from_currency": "USD",
                "to_currency": "JPY",
                "exchange_rate": "150.00000000",
                "rate_source": "MC02A_BOJ",
                "rate_type": "spot",
                "effective_at": eff,
            },
        )
        assert r_jpy.status_code == 201, r_jpy.text

        conv_overflow = client.post(
            "/api/v1/fx/convert",
            headers=hdrs,
            json={
                "amount": "9000000000000.00",
                "from_currency": "USD",
                "to_currency": "JPY",
                "as_of": as_of,
                "rate_source": "MC02A_BOJ",
                "rate_type": "spot",
            },
        )
        assert conv_overflow.status_code == 422, conv_overflow.text
        assert "numeric(18, 4)" in conv_overflow.json()["error"]["message"].lower()

        snap_overflow = client.post(
            "/api/v1/fx/snapshots",
            headers={**hdrs, "Idempotency-Key": f"mc02a-snap-ovf-{uuid.uuid4().hex}"},
            json={
                "source_object_type": "financial_amount",
                "source_object_id": str(uuid.uuid4()),
                "original_amount": "9000000000000.00",
                "original_currency": "USD",
                "target_currency": "JPY",
                "target_scope": "ad_hoc",
                "as_of": as_of,
                "rate_source": "MC02A_BOJ",
                "rate_type": "spot",
            },
        )
        assert snap_overflow.status_code == 422, snap_overflow.text

        # 3. Within NUMERIC(18, 4) boundary: 600000000000.00 USD * 150 = 90000000000000 <= 99999999999999.9999 -> 200 OK
        boundary_ok = client.post(
            "/api/v1/fx/convert",
            headers=hdrs,
            json={
                "amount": "600000000000.00",
                "from_currency": "USD",
                "to_currency": "JPY",
                "as_of": as_of,
                "rate_source": "MC02A_BOJ",
                "rate_type": "spot",
            },
        )
        assert boundary_ok.status_code == 200, boundary_ok.text
        assert Decimal(boundary_ok.json()["data"]["converted_amount"]) == Decimal("90000000000000.0000")
        assert Decimal(boundary_ok.json()["data"]["converted_amount"]) <= MAX_STORAGE_DECIMAL

        # 4. Negative credit note & zero & tiny positive/negative rounding without '-0.0000'
        neg = client.post(
            "/api/v1/fx/convert",
            headers=hdrs,
            json={
                "amount": "-100.00",
                "from_currency": "USD",
                "to_currency": "JPY",
                "as_of": as_of,
                "rate_source": "MC02A_BOJ",
                "rate_type": "spot",
            },
        )
        assert neg.status_code == 200, neg.text
        assert Decimal(neg.json()["data"]["converted_amount"]) == Decimal("-15000")

        zero = client.post(
            "/api/v1/fx/convert",
            headers=hdrs,
            json={
                "amount": "0.00",
                "from_currency": "USD",
                "to_currency": "JPY",
                "as_of": as_of,
                "rate_source": "MC02A_BOJ",
                "rate_type": "spot",
            },
        )
        assert zero.status_code == 200
        assert zero.json()["data"]["converted_amount"] in ("0.0000", "0")

        tiny_neg_to_jpy = client.post(
            "/api/v1/fx/convert",
            headers=hdrs,
            json={
                "amount": "-0.01",
                "from_currency": "USD",
                "to_currency": "JPY",
                "as_of": as_of,
                "rate_source": "MC02A_BOJ",
                "rate_type": "spot",
            },
        )
        assert tiny_neg_to_jpy.status_code == 200
        # -0.01 * 150 = -1.5 -> ROUND_HALF_UP rounds -1.5 to -2 in JPY!
        assert Decimal(tiny_neg_to_jpy.json()["data"]["converted_amount"]) == Decimal("-2")

        # Verify zero normalization when magnitude rounds below 0.5 JPY
        r_small = client.post(
            "/api/v1/fx/rates",
            headers={**hdrs, "Idempotency-Key": f"mc02a-small-{uuid.uuid4().hex}"},
            json={
                "from_currency": "KWD",
                "to_currency": "JPY",
                "exchange_rate": "4.00000000",
                "rate_source": "MC02A_KWD",
                "rate_type": "spot",
                "effective_at": eff,
            },
        )
        assert r_small.status_code == 201
        neg_zero = client.post(
            "/api/v1/fx/convert",
            headers=hdrs,
            json={
                "amount": "-0.001",
                "from_currency": "KWD",
                "to_currency": "JPY",
                "as_of": as_of,
                "rate_source": "MC02A_KWD",
                "rate_type": "spot",
            },
        )
        assert neg_zero.status_code == 200
        assert "-" not in str(neg_zero.json()["data"]["converted_amount"])


def test_mc02a_client_abac_unfiltered_snapshot_list_and_role_exemptions(
    app_engine, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    app = _make_app(app_engine)
    admin_email = f"mc02a-abac-adm-{uuid.uuid4().hex[:6]}@firm-a.test"
    partner_email = f"mc02a-abac-prt-{uuid.uuid4().hex[:6]}@firm-a.test"
    senior_email = f"mc02a-abac-snr-{uuid.uuid4().hex[:6]}@firm-a.test"
    firm_b_admin_email = f"mc02a-abac-b-{uuid.uuid4().hex[:6]}@firm-b.test"
    pw = "StrongMc02aAbac!123"

    _create_verified_user(
        app_session_factory,
        email=admin_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_ADMIN,
    )
    _create_verified_user(
        app_session_factory,
        email=partner_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PARTNER,
    )
    _, senior_mem_id = _create_verified_user(
        app_session_factory,
        email=senior_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_SENIOR,
    )
    _create_verified_user(
        app_session_factory,
        email=firm_b_admin_email,
        password=pw,
        firm_id=seeded_tenants.firm_b_id,
        role_id=ROLE_ADMIN,
    )

    # Create a second client inside Firm A + grant Senior read-only access ONLY to client_a_id (NOT client_a2)
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
        c2 = Client(
            firm_id=seeded_tenants.firm_a_id,
            client_code=f"MC02A-C2-{uuid.uuid4().hex[:6]}",
            legal_name="Restricted Client Two",
            functional_currency="EUR",
            status="active",
        )
        ts.add(c2)
        ts.flush()
        client_2_id = c2.id
        ts.add(
            ClientAccessGrant(
                firm_id=seeded_tenants.firm_a_id,
                membership_id=senior_mem_id,
                client_id=seeded_tenants.client_a_id,
                access_level="read",
                granted_by_membership_id=seeded_tenants.admin_membership_a_id,
            )
        )
        ts.flush()

    eff = "2026-12-01T00:00:00Z"
    as_of = "2026-12-02T00:00:00Z"
    with (
        TestClient(app) as admin_cli,
        TestClient(app) as partner_cli,
        TestClient(app) as senior_cli,
        TestClient(app) as firm_b_cli,
    ):
        hdrs_adm = _login(admin_cli, email=admin_email, password=pw, firm_id=seeded_tenants.firm_a_id)
        hdrs_prt = _login(partner_cli, email=partner_email, password=pw, firm_id=seeded_tenants.firm_a_id)
        hdrs_snr = _login(senior_cli, email=senior_email, password=pw, firm_id=seeded_tenants.firm_a_id)
        hdrs_b = _login(firm_b_cli, email=firm_b_admin_email, password=pw, firm_id=seeded_tenants.firm_b_id)

        r_rate = admin_cli.post(
            "/api/v1/fx/rates",
            headers={**hdrs_adm, "Idempotency-Key": f"mc02a-abac-r-{uuid.uuid4().hex}"},
            json={
                "from_currency": "CAD",
                "to_currency": "CHF",
                "exchange_rate": "0.65000000",
                "rate_source": "MC02A_ABAC",
                "rate_type": "spot",
                "effective_at": eff,
            },
        )
        assert r_rate.status_code == 201, r_rate.text

        # Admin creates one snapshot on Client A and one on Restricted Client Two
        snap_c1 = admin_cli.post(
            "/api/v1/fx/snapshots",
            headers={**hdrs_adm, "Idempotency-Key": f"mc02a-sc1-{uuid.uuid4().hex}"},
            json={
                "client_id": str(seeded_tenants.client_a_id),
                "source_object_type": "financial_amount",
                "source_object_id": str(uuid.uuid4()),
                "original_amount": "100.00",
                "original_currency": "CAD",
                "target_currency": "CHF",
                "target_scope": "ad_hoc",
                "as_of": as_of,
                "rate_source": "MC02A_ABAC",
                "rate_type": "spot",
            },
        )
        assert snap_c1.status_code == 201, snap_c1.text
        c1_snap_id = snap_c1.json()["data"]["id"]

        snap_c2 = admin_cli.post(
            "/api/v1/fx/snapshots",
            headers={**hdrs_adm, "Idempotency-Key": f"mc02a-sc2-{uuid.uuid4().hex}"},
            json={
                "client_id": str(client_2_id),
                "source_object_type": "financial_amount",
                "source_object_id": str(uuid.uuid4()),
                "original_amount": "200.00",
                "original_currency": "CAD",
                "target_currency": "CHF",
                "target_scope": "ad_hoc",
                "as_of": as_of,
                "rate_source": "MC02A_ABAC",
                "rate_type": "spot",
            },
        )
        assert snap_c2.status_code == 201, snap_c2.text
        c2_snap_id = snap_c2.json()["data"]["id"]

        # 1. Restricted Senior omitting client_id sees ONLY Client A snapshot, NEVER Client Two!
        unfiltered = senior_cli.get("/api/v1/fx/snapshots", headers=hdrs_snr)
        assert unfiltered.status_code == 200, unfiltered.text
        returned_ids = {row["id"] for row in unfiltered.json()["data"]}
        assert c1_snap_id in returned_ids
        assert c2_snap_id not in returned_ids

        # 2. Restricted Senior explicitly requesting Client Two -> 403 Forbidden
        denied_c2 = senior_cli.get(
            f"/api/v1/fx/snapshots?client_id={client_2_id}", headers=hdrs_snr
        )
        assert denied_c2.status_code == 403, denied_c2.text

        # 3. Read-only Senior trying to write a snapshot on Client A -> 403 Forbidden (require_write)
        denied_write = senior_cli.post(
            "/api/v1/fx/snapshots",
            headers={**hdrs_snr, "Idempotency-Key": f"mc02a-ro-{uuid.uuid4().hex}"},
            json={
                "client_id": str(seeded_tenants.client_a_id),
                "source_object_type": "financial_amount",
                "source_object_id": str(uuid.uuid4()),
                "original_amount": "50.00",
                "original_currency": "CAD",
                "target_currency": "CHF",
                "target_scope": "ad_hoc",
                "as_of": as_of,
                "rate_source": "MC02A_ABAC",
                "rate_type": "spot",
            },
        )
        assert denied_write.status_code == 403, denied_write.text

        # 4. Canonical partner_approver CAN list both Firm A clients cleanly without per-client grant rows
        partner_list = partner_cli.get("/api/v1/fx/snapshots", headers=hdrs_prt)
        assert partner_list.status_code == 200, partner_list.text
        partner_ids = {row["id"] for row in partner_list.json()["data"]}
        assert c1_snap_id in partner_ids
        assert c2_snap_id in partner_ids

        # 5. Firm B admin cannot see any Firm A snapshots via FORCE RLS
        firm_b_list = firm_b_cli.get("/api/v1/fx/snapshots", headers=hdrs_b)
        assert firm_b_list.status_code == 200
        b_ids = {row["id"] for row in firm_b_list.json()["data"]}
        assert c1_snap_id not in b_ids
        assert c2_snap_id not in b_ids
