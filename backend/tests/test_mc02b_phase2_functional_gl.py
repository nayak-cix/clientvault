"""MC-02B Phase 2 tests: functional-currency GL, CoA classification, FX policy, SoD, RLS/ABAC, and exception FX snapshot fix."""

from __future__ import annotations

import base64
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.config import AppSettings
from app.db.models.accounting import ChartOfAccount, JournalEntry
from app.db.models.governance import AuditEvent
from app.db.models.operations import ExceptionRecord
from app.db.models.rag import ClientAccessGrant
from app.db.session import tenant_session
from app.main import create_app
from tests.conftest import SeededTenants
from tests.test_phase3_auth_and_sessions import _create_verified_user
from tests.test_phase4_transactions_and_documents import _login

ROLE_ADMIN = uuid.UUID("10000000-0000-4000-8000-000000000001")
ROLE_PARTNER = uuid.UUID("10000000-0000-4000-8000-000000000002")
ROLE_SENIOR = uuid.UUID("10000000-0000-4000-8000-000000000003")
ROLE_PREPARER = uuid.UUID("10000000-0000-4000-8000-000000000004")
ROLE_AUDITOR = uuid.UUID("10000000-0000-4000-8000-000000000005")


def _make_app(app_engine):
    mfa_key = base64.urlsafe_b64encode(b"mc02b-p2-mfa-test-key-32-bytes00").decode("ascii")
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


def test_phase2_tables_rls_grants_and_rbac_seed(migrator_engine, app_session_factory, seeded_tenants: SeededTenants) -> None:
    with migrator_engine.connect() as conn:
        for table in ("entity_fx_policies", "journal_entries"):
            rls, force = conn.execute(
                text(
                    """
                    SELECT relrowsecurity, relforcerowsecurity
                    FROM pg_class
                    WHERE relnamespace = 'public'::regnamespace AND relname = :t
                    """
                ),
                {"t": table},
            ).one()
            assert (rls, force) == (True, True), f"FORCE RLS missing on {table}"

            can_delete = conn.execute(
                text("SELECT has_table_privilege('clientvault_app', :t, 'DELETE')"),
                {"t": table},
            ).scalar_one()
            assert can_delete is False, f"clientvault_app must not have DELETE on {table}"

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
        assert {"journals:read", "journals:create"}.issubset(preparer_perms)
        assert "journals:post" not in preparer_perms
        assert "journals:reverse" not in preparer_perms
        assert "fx:policy_manage" not in preparer_perms
        assert "fx:revalue" not in preparer_perms

        auditor_perms = set(
            conn.execute(
                text(
                    """
                    SELECT p.code
                    FROM permissions p
                    JOIN role_permissions rp ON rp.permission_id = p.id
                    JOIN roles r ON r.id = rp.role_id
                    WHERE r.code = 'read_only_auditor'
                    """
                )
            ).scalars().all()
        )
        assert "journals:read" in auditor_perms
        assert "journals:create" not in auditor_perms
        assert "fx:policy_manage" not in auditor_perms

    # Cross-tenant composite FK isolation on journal_entries
    with pytest.raises(IntegrityError):
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.execute(
                text(
                    """
                    INSERT INTO journal_entries
                      (firm_id, client_id, period_id, journal_ref, idempotency_key,
                       entry_kind, entry_date, description, functional_currency,
                       created_by_membership_id)
                    VALUES
                      (:fa, :cb, :pa, 'JE-CROSS', 'je-cross-1',
                       'standard', '2026-12-08', 'Cross tenant attempt', 'INR', :ma)
                    """
                ),
                {
                    "fa": seeded_tenants.firm_a_id,
                    "cb": seeded_tenants.client_b_id,
                    "pa": seeded_tenants.period_a_id,
                    "ma": seeded_tenants.admin_membership_a_id,
                },
            )


def test_phase2_db_triggers_balance_sod_and_immutability(
    app_session_factory, seeded_tenants: SeededTenants
) -> None:
    firm_a = seeded_tenants.firm_a_id
    client_a = seeded_tenants.client_a_id
    period_a = seeded_tenants.period_a_id
    creator_id = seeded_tenants.admin_membership_a_id

    # Create a second membership in firm A for valid SoD approval
    second_user_id = uuid.uuid4()
    approver_membership_id = uuid.uuid4()
    with tenant_session(app_session_factory, firm_a) as s:
        s.execute(
            text(
                """
                INSERT INTO users (id, email, full_name, password_hash, password_algo, status)
                VALUES (:u, :e, 'Second Approver', 'hash', 'argon2id', 'active')
                """
            ),
            {"u": second_user_id, "e": f"mc02b-appr-{uuid.uuid4().hex[:6]}@firm-a.test"},
        )
        s.execute(
            text(
                """
                INSERT INTO firm_memberships (id, firm_id, user_id, role_id, status)
                VALUES (:m, :f, :u, :r, 'active')
                """
            ),
            {"m": approver_membership_id, "f": firm_a, "u": second_user_id, "r": ROLE_PARTNER},
        )
        coa_dr = ChartOfAccount(
            firm_id=firm_a,
            client_id=client_a,
            account_code=f"1010-{uuid.uuid4().hex[:4]}",
            account_name="USD Cash",
            account_type="asset",
            normal_balance="debit",
            currency="USD",
        )
        coa_cr = ChartOfAccount(
            firm_id=firm_a,
            client_id=client_a,
            account_code=f"4010-{uuid.uuid4().hex[:4]}",
            account_name="Service Revenue",
            account_type="revenue",
            normal_balance="credit",
            currency="INR",
        )
        s.add_all([coa_dr, coa_cr])
        s.flush()
        coa_dr_id, coa_cr_id = coa_dr.id, coa_cr.id

    # 1. Existing/new CoA defaults to unclassified & cannot enable fx_revalue_enabled
    with tenant_session(app_session_factory, firm_a) as s:
        row = s.execute(select(ChartOfAccount).where(ChartOfAccount.id == coa_dr_id)).scalar_one()
        assert row.monetary_classification == "unclassified"
        assert row.fx_revalue_enabled is False

    with pytest.raises(IntegrityError):
        with tenant_session(app_session_factory, firm_a) as s:
            s.execute(
                text("UPDATE chart_of_accounts SET fx_revalue_enabled = true WHERE id = :id"),
                {"id": coa_dr_id},
            )

    # 2. requires_approval is immutable even on draft journal_entries
    draft_je_id = uuid.uuid4()
    with tenant_session(app_session_factory, firm_a) as s:
        s.execute(
            text(
                """
                INSERT INTO journal_entries
                  (id, firm_id, client_id, period_id, journal_ref, idempotency_key,
                   entry_kind, entry_date, description, functional_currency,
                   requires_approval, created_by_membership_id)
                VALUES
                  (:id, :f, :c, :p, :ref, :idem,
                   'standard', '2026-12-08', 'Immutable approval flag test', 'INR',
                   true, :creator)
                """
            ),
            {
                "id": draft_je_id,
                "f": firm_a,
                "c": client_a,
                "p": period_a,
                "ref": f"JE-FLAG-{uuid.uuid4().hex[:6]}",
                "idem": f"je-flag-{uuid.uuid4().hex[:8]}",
                "creator": creator_id,
            },
        )
    with pytest.raises(DBAPIError, match="Immutable governance fields"):
        with tenant_session(app_session_factory, firm_a) as s:
            s.execute(
                text("UPDATE journal_entries SET requires_approval = false WHERE id = :id"),
                {"id": draft_je_id},
            )

    # 3. DB SoD prevents self-approval when requires_approval = true
    with pytest.raises(IntegrityError):
        with tenant_session(app_session_factory, firm_a) as s:
            s.execute(
                text("UPDATE journal_entries SET approved_by_membership_id = :c WHERE id = :id"),
                {"c": creator_id, "id": draft_je_id},
            )

    # 4. Deferred balance trigger rejects unbalanced posted journal at commit
    unbal_je_id = uuid.uuid4()
    with pytest.raises(DBAPIError, match="unbalanced|header totals|at least 2"):
        with tenant_session(app_session_factory, firm_a) as s:
            s.execute(
                text(
                    """
                    INSERT INTO journal_entries
                      (id, firm_id, client_id, period_id, journal_ref, idempotency_key,
                       entry_kind, entry_date, description, functional_currency,
                       total_functional_debit, total_functional_credit,
                       status, requires_approval, created_by_membership_id, approved_by_membership_id, posted_at)
                    VALUES
                      (:id, :f, :c, :p, :ref, :idem,
                       'standard', '2026-12-08', 'Unbalanced test', 'INR',
                       100.0000, 100.0000, 'posted', true, :creator, :approver, now())
                    """
                ),
                {
                    "id": unbal_je_id,
                    "f": firm_a,
                    "c": client_a,
                    "p": period_a,
                    "ref": f"JE-UNBAL-{uuid.uuid4().hex[:6]}",
                    "idem": f"je-unbal-{uuid.uuid4().hex[:8]}",
                    "creator": creator_id,
                    "approver": approver_membership_id,
                },
            )
            s.execute(
                text(
                    """
                    INSERT INTO ledger_entries
                      (firm_id, client_id, period_id, gl_account_id, journal_entry_id, line_number,
                       journal_batch_ref, entry_date, debit_amount, credit_amount, currency,
                       transaction_currency, transaction_debit_amount, transaction_credit_amount,
                       functional_currency, functional_debit_amount, functional_credit_amount,
                       applied_rate, conversion_direction, status, approved_by_membership_id)
                    VALUES
                      (:f, :c, :p, :dr, :je, 1, 'UNBAL', '2026-12-08', 100.0000, 0.0000, 'INR',
                       'INR', 100.0000, 0.0000, 'INR', 100.0000, 0.0000, 1.0, 'identity', 'posted', :approver),
                      (:f, :c, :p, :cr, :je, 2, 'UNBAL', '2026-12-08', 0.0000, 99.0000, 'INR',
                       'INR', 0.0000, 99.0000, 'INR', 0.0000, 99.0000, 1.0, 'identity', 'posted', :approver)
                    """
                ),
                {
                    "f": firm_a,
                    "c": client_a,
                    "p": period_a,
                    "dr": coa_dr_id,
                    "cr": coa_cr_id,
                    "je": unbal_je_id,
                    "approver": approver_membership_id,
                },
            )

    # 5. Balanced posted journal succeeds AND new functional/FX columns are immutable
    bal_je_id = uuid.uuid4()
    le1_id = uuid.uuid4()
    with tenant_session(app_session_factory, firm_a) as s:
        s.execute(
            text(
                """
                INSERT INTO journal_entries
                  (id, firm_id, client_id, period_id, journal_ref, idempotency_key,
                   entry_kind, entry_date, description, functional_currency,
                   total_functional_debit, total_functional_credit,
                   status, requires_approval, created_by_membership_id, approved_by_membership_id, posted_at)
                VALUES
                  (:id, :f, :c, :p, :ref, :idem,
                   'standard', '2026-12-08', 'Balanced posted test', 'INR',
                   8400.0000, 8400.0000, 'posted', true, :creator, :approver, now())
                """
            ),
            {
                "id": bal_je_id,
                "f": firm_a,
                "c": client_a,
                "p": period_a,
                "ref": f"JE-BAL-{uuid.uuid4().hex[:6]}",
                "idem": f"je-bal-{uuid.uuid4().hex[:8]}",
                "creator": creator_id,
                "approver": approver_membership_id,
            },
        )
        s.execute(
            text(
                """
                INSERT INTO ledger_entries
                  (id, firm_id, client_id, period_id, gl_account_id, journal_entry_id, line_number,
                   journal_batch_ref, entry_date, debit_amount, credit_amount, currency,
                   transaction_currency, transaction_debit_amount, transaction_credit_amount,
                   functional_currency, functional_debit_amount, functional_credit_amount,
                   applied_rate, conversion_direction, rate_source, rate_type, rate_effective_at,
                   status, approved_by_membership_id)
                VALUES
                  (:le1, :f, :c, :p, :dr, :je, 1, 'BAL', '2026-12-08', 100.0000, 0.0000, 'USD',
                   'USD', 100.0000, 0.0000, 'INR', 8400.0000, 0.0000, 84.0, 'direct', 'RBI', 'spot', '2026-12-08T00:00:00Z', 'posted', :approver),
                  (:le2, :f, :c, :p, :cr, :je, 2, 'BAL', '2026-12-08', 0.0000, 8400.0000, 'INR',
                   'INR', 0.0000, 8400.0000, 'INR', 0.0000, 8400.0000, 1.0, 'identity', NULL, NULL, NULL, 'posted', :approver)
                """
            ),
            {
                "le1": le1_id,
                "le2": uuid.uuid4(),
                "f": firm_a,
                "c": client_a,
                "p": period_a,
                "dr": coa_dr_id,
                "cr": coa_cr_id,
                "je": bal_je_id,
                "approver": approver_membership_id,
            },
        )

    with pytest.raises(DBAPIError, match="Immutable financial fields"):
        with tenant_session(app_session_factory, firm_a) as s:
            s.execute(
                text("UPDATE ledger_entries SET functional_debit_amount = 8500.0000 WHERE id = :id"),
                {"id": le1_id},
            )

    with pytest.raises(DBAPIError, match="Immutable financial fields"):
        with tenant_session(app_session_factory, firm_a) as s:
            s.execute(
                text("UPDATE ledger_entries SET applied_rate = 85.000000000000 WHERE id = :id"),
                {"id": le1_id},
            )


def test_phase2_api_policy_coa_journals_abac_and_exception_snapshot_fix(
    app_engine, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    app = _make_app(app_engine)
    pw = "StrongMc02bPass!123"
    partner_email = f"mc02b-partner-{uuid.uuid4().hex[:6]}@firm-a.test"
    preparer_email = f"mc02b-prep-{uuid.uuid4().hex[:6]}@firm-a.test"

    _create_verified_user(
        app_session_factory,
        email=partner_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PARTNER,
    )
    prep_user_id, prep_membership_id = _create_verified_user(
        app_session_factory,
        email=preparer_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PREPARER,
    )

    # Give preparer access to client_a only, NOT a newly created client_2
    with TestClient(app) as partner_cli, TestClient(app) as prep_cli:
        partner_hdrs = _login(
            partner_cli, email=partner_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )
        prep_hdrs = _login(
            prep_cli, email=preparer_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )

        # Create two clients (INR functional currency) + periods + CoA
        c1_resp = partner_cli.post(
            "/api/v1/clients",
            headers=partner_hdrs,
            json={
                "client_code": f"MC02B-C1-{uuid.uuid4().hex[:5]}",
                "legal_name": "Allowed Entity Ltd",
                "functional_currency": "INR",
            },
        )
        assert c1_resp.status_code == 201, c1_resp.text
        c1_id = uuid.UUID(c1_resp.json()["data"]["id"])

        c2_resp = partner_cli.post(
            "/api/v1/clients",
            headers=partner_hdrs,
            json={
                "client_code": f"MC02B-C2-{uuid.uuid4().hex[:5]}",
                "legal_name": "Restricted Entity Ltd",
                "functional_currency": "INR",
            },
        )
        assert c2_resp.status_code == 201, c2_resp.text
        c2_id = uuid.UUID(c2_resp.json()["data"]["id"])

        p1 = partner_cli.post(
            "/api/v1/periods",
            headers=partner_hdrs,
            json={
                "client_id": str(c1_id),
                "period_code": "2026-12",
                "period_name": "Dec 2026",
                "start_date": "2026-12-01",
                "end_date": "2026-12-31",
            },
        ).json()["data"]
        p2 = partner_cli.post(
            "/api/v1/periods",
            headers=partner_hdrs,
            json={
                "client_id": str(c2_id),
                "period_code": "2026-12",
                "period_name": "Dec 2026",
                "start_date": "2026-12-01",
                "end_date": "2026-12-31",
            },
        ).json()["data"]

        # Grant preparer write access strictly to c1_id
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.add(
                ClientAccessGrant(
                    firm_id=seeded_tenants.firm_a_id,
                    membership_id=prep_membership_id,
                    client_id=c1_id,
                    access_level="investigate",
                    granted_by_membership_id=seeded_tenants.admin_membership_a_id,
                )
            )

        # Verify default FX policy matches amended D1-D10
        eff = partner_cli.get("/api/v1/fx/policies/effective", headers=partner_hdrs)
        assert eff.status_code == 200, eff.text
        eff_data = eff.json()["data"]
        assert eff_data["scope"] == "system_default"
        assert eff_data["allow_legacy_single_sided_posting"] is True
        assert eff_data["revaluation_reversal_policy"] == "no_reversal_cumulative"
        assert eff_data["spot_rate_max_age_hours"] == 72
        assert eff_data["closing_rate_max_age_hours"] == 24
        assert eff_data["allow_inverse_rates"] is True
        assert eff_data["allow_cross_currency_gl_posting"] is True
        assert eff_data["rounding_policy"] == "ROUND_HALF_UP"
        assert eff_data["require_revaluation_before_close"] is False
        assert eff_data["auto_post_requires_approval"] is True

        # Preparer cannot mutate FX policy (403)
        denied_pol = prep_cli.put(
            "/api/v1/fx/policies",
            headers=prep_hdrs,
            json={"change_reason": "Unauthorized change attempt"},
        )
        assert denied_pol.status_code == 403

        # Partner configures client-specific FX policy override (audited)
        pol_put = partner_cli.put(
            "/api/v1/fx/policies",
            headers=partner_hdrs,
            json={
                "client_id": str(c1_id),
                "revaluation_reversal_policy": "auto_reverse_next_period",
                "spot_rate_max_age_hours": 48,
                "closing_rate_max_age_hours": 12,
                "max_rounding_residual_abs": "0.0500",
                "require_revaluation_before_close": True,
                "change_reason": "Client audit policy approval",
            },
        )
        assert pol_put.status_code == 201, pol_put.text
        assert pol_put.json()["data"]["scope"] == "client_override"
        assert pol_put.json()["data"]["spot_rate_max_age_hours"] == 48

        # Create CoA accounts on c1 & c2
        coa1_dr = partner_cli.post(
            "/api/v1/accounts/chart-of-accounts",
            headers=partner_hdrs,
            json={
                "client_id": str(c1_id),
                "account_code": "1010",
                "account_name": "USD Receivable",
                "account_type": "asset",
                "normal_balance": "debit",
                "currency": "INR",
            },
        ).json()["data"]
        assert coa1_dr["monetary_classification"] == "unclassified"

        coa1_cr = partner_cli.post(
            "/api/v1/accounts/chart-of-accounts",
            headers=partner_hdrs,
            json={
                "client_id": str(c1_id),
                "account_code": "4010",
                "account_name": "Export Revenue",
                "account_type": "revenue",
                "normal_balance": "credit",
                "currency": "INR",
            },
        ).json()["data"]

        # Classify coa1_dr as monetary + revaluable
        cls_resp = partner_cli.patch(
            f"/api/v1/accounts/chart-of-accounts/{coa1_dr['id']}/classification",
            headers=partner_hdrs,
            json={
                "monetary_classification": "monetary",
                "fx_revalue_enabled": True,
                "fx_treatment_role": "none",
                "historical_rate_tracking": False,
                "change_reason": "IAS 21.16 trade receivable classification",
            },
        )
        assert cls_resp.status_code == 200, cls_resp.text
        assert cls_resp.json()["data"]["monetary_classification"] == "monetary"
        assert cls_resp.json()["data"]["fx_revalue_enabled"] is True

        # Register immutable FX rate USD->INR = 84.50000000
        fx_rate_resp = partner_cli.post(
            "/api/v1/fx/rates",
            headers=partner_hdrs,
            json={
                "from_currency": "USD",
                "to_currency": "INR",
                "exchange_rate": "84.50000000",
                "rate_source": "RBI",
                "rate_type": "spot",
                "effective_at": "2026-12-10T00:00:00Z",
            },
        )
        assert fx_rate_resp.status_code == 201, fx_rate_resp.text
        fx_rate = fx_rate_resp.json()["data"]

        # Preparer creates balanced FX draft journal on allowed c1_id (idempotent)
        je_payload = {
            "client_id": str(c1_id),
            "period_id": p1["id"],
            "journal_ref": "JE-MC02B-001",
            "idempotency_key": f"je-mc02b-{uuid.uuid4().hex[:8]}",
            "entry_kind": "initial_recognition",
            "entry_date": "2026-12-10",
            "description": "USD 100 export invoice recognition",
            "lines": [
                {
                    "gl_account_id": coa1_dr["id"],
                    "transaction_currency": "USD",
                    "transaction_debit_amount": "100.0000",
                    "functional_debit_amount": "8450.0000",
                    "fx_rate_id": fx_rate["id"],
                    "applied_rate": "84.500000000000",
                    "conversion_direction": "direct",
                    "rate_source": "RBI",
                    "rate_type": "spot",
                    "rate_effective_at": "2026-12-10T00:00:00Z",
                },
                {
                    "gl_account_id": coa1_cr["id"],
                    "transaction_currency": "USD",
                    "transaction_credit_amount": "100.0000",
                    "functional_credit_amount": "8450.0000",
                    "fx_rate_id": fx_rate["id"],
                    "applied_rate": "84.500000000000",
                    "conversion_direction": "direct",
                    "rate_source": "RBI",
                    "rate_type": "spot",
                    "rate_effective_at": "2026-12-10T00:00:00Z",
                },
            ],
        }
        j_create = prep_cli.post("/api/v1/journals", headers=prep_hdrs, json=je_payload)
        assert j_create.status_code == 201, j_create.text
        je_data = j_create.json()["data"]
        assert je_data["functional_currency"] == "INR"
        assert Decimal(je_data["total_functional_debit"]) == Decimal("8450.0000")
        assert je_data["requires_approval"] is True
        assert len(je_data["lines"]) == 2
        assert je_data["lines"][0]["fx_rate_id"] == fx_rate["id"]

        # Idempotent replay returns 200
        j_replay = prep_cli.post("/api/v1/journals", headers=prep_hdrs, json=je_payload)
        assert j_replay.status_code == 200
        assert j_replay.json()["meta"]["idempotent_replay"] is True
        assert j_replay.json()["data"]["id"] == je_data["id"]

        # Client functional_currency mutation is now blocked because journal exists
        upd_c1 = partner_cli.patch(
            f"/api/v1/clients/{c1_id}",
            headers=partner_hdrs,
            json={"functional_currency": "USD"},
        )
        assert upd_c1.status_code == 409

        # Partner creates journal on restricted c2_id -> preparer cannot see it via GET or unfiltered list
        coa2_a = partner_cli.post(
            "/api/v1/accounts/chart-of-accounts",
            headers=partner_hdrs,
            json={
                "client_id": str(c2_id),
                "account_code": "1010",
                "account_name": "Cash",
                "account_type": "asset",
                "normal_balance": "debit",
                "currency": "INR",
            },
        ).json()["data"]
        coa2_b = partner_cli.post(
            "/api/v1/accounts/chart-of-accounts",
            headers=partner_hdrs,
            json={
                "client_id": str(c2_id),
                "account_code": "4010",
                "account_name": "Revenue",
                "account_type": "revenue",
                "normal_balance": "credit",
                "currency": "INR",
            },
        ).json()["data"]
        j2_resp = partner_cli.post(
            "/api/v1/journals",
            headers=partner_hdrs,
            json={
                "client_id": str(c2_id),
                "period_id": p2["id"],
                "journal_ref": "JE-MC02B-RESTRICTED",
                "idempotency_key": f"je-c2-{uuid.uuid4().hex[:8]}",
                "entry_date": "2026-12-10",
                "description": "Restricted client journal",
                "lines": [
                    {
                        "gl_account_id": coa2_a["id"],
                        "transaction_currency": "INR",
                        "transaction_debit_amount": "500.0000",
                        "functional_debit_amount": "500.0000",
                    },
                    {
                        "gl_account_id": coa2_b["id"],
                        "transaction_currency": "INR",
                        "transaction_credit_amount": "500.0000",
                        "functional_credit_amount": "500.0000",
                    },
                ],
            },
        )
        assert j2_resp.status_code == 201, j2_resp.text
        j2_id = j2_resp.json()["data"]["id"]

        assert prep_cli.get(f"/api/v1/journals/{j2_id}", headers=prep_hdrs).status_code == 403
        unfiltered = prep_cli.get("/api/v1/journals", headers=prep_hdrs)
        assert unfiltered.status_code == 200
        seen_ids = {r["id"] for r in unfiltered.json()["data"]}
        assert je_data["id"] in seen_ids
        assert j2_id not in seen_ids

        # Authorized defect fix verification: ExceptionRecord.impact_amount FX snapshot creation
        exc_id = uuid.uuid4()
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.add(
                ExceptionRecord(
                    id=exc_id,
                    firm_id=seeded_tenants.firm_a_id,
                    client_id=c1_id,
                    period_id=uuid.UUID(p1["id"]),
                    exception_ref=f"EXC-FX-{uuid.uuid4().hex[:6]}",
                    title="FX Variance Exception",
                    flagged_reason="Bank amount mismatch",
                    required_action="Investigate",
                    severity="medium",
                    impact_amount=Decimal("100.0000"),
                    currency="USD",
                )
            )
        # Mismatched amount rejected with 422
        bad_snap = partner_cli.post(
            "/api/v1/fx/snapshots",
            headers=partner_hdrs,
            json={
                "source_object_type": "exception",
                "source_object_id": str(exc_id),
                "original_amount": "50.0000",
                "original_currency": "USD",
                "target_currency": "INR",
                "target_scope": "client_functional",
                "rate_source": "RBI",
                "rate_type": "spot",
                "as_of": "2026-12-10T12:00:00Z",
            },
        )
        assert bad_snap.status_code == 422, bad_snap.text

        # Valid exception snapshot succeeds and converts 100 USD -> 8450 INR
        good_snap = partner_cli.post(
            "/api/v1/fx/snapshots",
            headers=partner_hdrs,
            json={
                "source_object_type": "exception",
                "source_object_id": str(exc_id),
                "target_currency": "INR",
                "target_scope": "client_functional",
                "rate_source": "RBI",
                "rate_type": "spot",
                "as_of": "2026-12-10T12:00:00Z",
            },
        )
        assert good_snap.status_code == 201, good_snap.text
        snap_data = good_snap.json()["data"]
        assert Decimal(snap_data["original_amount"]) == Decimal("100.0000")
        assert Decimal(snap_data["converted_amount"]) == Decimal("8450.0000")

        # Audit events recorded for policy, CoA classification, and draft journal
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            actions = set(
                s.execute(
                    select(AuditEvent.action).where(
                        AuditEvent.firm_id == seeded_tenants.firm_a_id
                    )
                ).scalars().all()
            )
            assert "fx.policy_created" in actions
            assert "coa.classification_updated" in actions
            assert "journal.draft_created" in actions
