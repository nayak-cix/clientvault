"""MC-02B Phases 3–9 PostgreSQL integration tests: initial recognition, revaluation, settlement, lifecycle/reversals, presentation translation, consolidation ABAC, concurrency, and RLS."""

from __future__ import annotations

import base64
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text

from app.core.config import AppSettings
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


def _make_app(app_engine):
    mfa_key = base64.urlsafe_b64encode(b"mc02b-p37-mfa-test-key-32-bytes0").decode("ascii")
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


def _create_coa(cli, hdrs, client_id, code, name, acct_type, norm_bal, ccy="INR", **extra):
    r = cli.post(
        "/api/v1/accounts/chart-of-accounts",
        headers=hdrs,
        json={
            "client_id": str(client_id),
            "account_code": code,
            "account_name": name,
            "account_type": acct_type,
            "normal_balance": norm_bal,
            "currency": ccy,
            **extra,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["data"]


def _register_rate(cli, hdrs, frm, to, rate, src, rtype, eff):
    r = cli.post(
        "/api/v1/fx/rates",
        headers=hdrs,
        json={
            "from_currency": frm,
            "to_currency": to,
            "exchange_rate": rate,
            "rate_source": src,
            "rate_type": rtype,
            "effective_at": eff,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["data"]


def test_phase3_to_7_end_to_end_ias21_lifecycle(
    app_engine, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    app = _make_app(app_engine)
    pw = "StrongMc02bFull!123"
    maker_email = f"mc02b-maker-{uuid.uuid4().hex[:6]}@firm-a.test"
    checker_email = f"mc02b-checker-{uuid.uuid4().hex[:6]}@firm-a.test"
    _create_verified_user(
        app_session_factory,
        email=maker_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_SENIOR,
    )
    _create_verified_user(
        app_session_factory,
        email=checker_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PARTNER,
    )

    with TestClient(app) as maker_cli, TestClient(app) as checker_cli:
        maker_hdrs = _login(maker_cli, email=maker_email, password=pw, firm_id=seeded_tenants.firm_a_id)
        checker_hdrs = _login(checker_cli, email=checker_email, password=pw, firm_id=seeded_tenants.firm_a_id)

        # Client with INR functional currency & two periods (Dec 2026 & Jan 2027)
        client_id = uuid.UUID(
            checker_cli.post(
                "/api/v1/clients",
                headers=checker_hdrs,
                json={
                    "client_code": f"IAS21-{uuid.uuid4().hex[:5]}",
                    "legal_name": "IAS21 Global Exports Ltd",
                    "functional_currency": "INR",
                },
            ).json()["data"]["id"]
        )
        p_dec = checker_cli.post(
            "/api/v1/periods",
            headers=checker_hdrs,
            json={
                "client_id": str(client_id),
                "period_code": "2026-12",
                "period_name": "Dec 2026",
                "start_date": "2026-12-01",
                "end_date": "2026-12-31",
            },
        ).json()["data"]
        p_jan = checker_cli.post(
            "/api/v1/periods",
            headers=checker_hdrs,
            json={
                "client_id": str(client_id),
                "period_code": "2027-01",
                "period_name": "Jan 2027",
                "start_date": "2027-01-01",
                "end_date": "2027-01-31",
            },
        ).json()["data"]

        # Create CoA: AR (monetary, revalue), Cash (monetary), Revenue, Equity (historical), Unrealized/Realized FX, Rounding
        ar_gl = _create_coa(
            checker_cli, checker_hdrs, client_id, "1200", "Trade Receivables", "asset", "debit", "INR",
            monetary_classification="monetary", fx_revalue_enabled=True,
        )
        cash_gl = _create_coa(
            checker_cli, checker_hdrs, client_id, "1010", "Operating Bank INR", "asset", "debit", "INR",
            monetary_classification="monetary", fx_revalue_enabled=False,
        )
        unclass_gl = _create_coa(
            checker_cli, checker_hdrs, client_id, "1300", "Unclassified Advance", "asset", "debit", "INR",
        )
        ppe_gl = _create_coa(
            checker_cli, checker_hdrs, client_id, "1500", "Imported Equipment", "asset", "debit", "INR",
            monetary_classification="non_monetary_historical", historical_rate_tracking=True,
        )
        rev_gl = _create_coa(
            checker_cli, checker_hdrs, client_id, "4000", "Export Revenue", "revenue", "credit", "INR",
            monetary_classification="not_applicable",
        )
        eq_gl = _create_coa(
            checker_cli, checker_hdrs, client_id, "3000", "Share Capital", "equity", "credit", "INR",
            monetary_classification="non_monetary_historical", historical_rate_tracking=True,
        )
        unrel_gl = _create_coa(
            checker_cli, checker_hdrs, client_id, "7100", "Unrealized FX Gain/Loss", "revenue", "credit", "INR",
            monetary_classification="not_applicable", fx_treatment_role="unrealized_gain_loss",
        )
        rel_gl = _create_coa(
            checker_cli, checker_hdrs, client_id, "7200", "Realized FX Gain/Loss", "revenue", "credit", "INR",
            monetary_classification="not_applicable", fx_treatment_role="realized_gain_loss",
        )
        round_gl = _create_coa(
            checker_cli, checker_hdrs, client_id, "7300", "FX Rounding Variance", "expense", "debit", "INR",
            monetary_classification="not_applicable", fx_treatment_role="fx_rounding_variance",
        )

        rbi_src = f"RBI-{uuid.uuid4().hex[:6]}"
        ecb_src = f"ECB-{uuid.uuid4().hex[:6]}"
        # Configure client policy: require_revaluation_before_close=True, max_rounding_residual_abs=0.05, auto_post_requires_approval=True
        pol_r = checker_cli.put(
            "/api/v1/fx/policies",
            headers=checker_hdrs,
            json={
                "client_id": str(client_id),
                "revaluation_reversal_policy": "no_reversal_cumulative",
                "spot_rate_max_age_hours": 72,
                "closing_rate_max_age_hours": 24,
                "preferred_rate_source": rbi_src,
                "rounding_policy": "ROUND_HALF_UP",
                "max_rounding_residual_abs": "0.0500",
                "require_revaluation_before_close": True,
                "auto_post_requires_approval": True,
                "income_expense_translation_method": "period_average",
                "default_unrealized_fx_gl_account_id": unrel_gl["id"],
                "default_realized_fx_gl_account_id": rel_gl["id"],
                "default_rounding_gl_account_id": round_gl["id"],
                "change_reason": "Configure full IAS 21 entity FX policy",
            },
        )
        assert pol_r.status_code == 201, pol_r.text

        # Register FX rates:
        # Dec 10 spot: 1 USD = 80.00 INR
        _register_rate(checker_cli, checker_hdrs, "USD", "INR", "80.00000000", rbi_src, "spot", "2026-12-10T00:00:00Z")
        # Dec 31 closing: 1 USD = 85.00 INR
        _register_rate(checker_cli, checker_hdrs, "USD", "INR", "85.00000000", rbi_src, "closing", "2026-12-31T12:00:00Z")
        # Jan 15 spot (settlement): 1 USD = 86.00 INR
        _register_rate(checker_cli, checker_hdrs, "USD", "INR", "86.00000000", rbi_src, "spot", "2027-01-15T12:00:00Z")
        # Presentation translation rates INR -> EUR (inverse or direct)
        _register_rate(checker_cli, checker_hdrs, "INR", "EUR", "0.01100000", ecb_src, "closing", "2026-12-31T12:00:00Z")
        _register_rate(checker_cli, checker_hdrs, "INR", "EUR", "0.01080000", ecb_src, "average", "2026-12-31T12:00:00Z")
        _register_rate(checker_cli, checker_hdrs, "INR", "EUR", "0.01050000", ecb_src, "spot", "2026-12-10T12:00:00Z")

        # ── PHASE 3: Initial Recognition (USD 100 invoice -> INR 8000) ──
        rec_r = maker_cli.post(
            "/api/v1/journals/recognize",
            headers=maker_hdrs,
            json={
                "client_id": str(client_id),
                "period_id": p_dec["id"],
                "journal_ref": "INV-USD-100",
                "idempotency_key": f"rec-inv-{uuid.uuid4().hex[:8]}",
                "transaction_date": "2026-12-10",
                "description": "USD 100 export sales invoice",
                "lines": [
                    {"gl_account_id": ar_gl["id"], "transaction_currency": "USD", "debit_amount": "100.0000"},
                    {"gl_account_id": rev_gl["id"], "transaction_currency": "USD", "credit_amount": "100.0000"},
                ],
            },
        )
        assert rec_r.status_code == 201, rec_r.text
        inv_je = rec_r.json()["data"]
        assert Decimal(inv_je["total_functional_debit"]) == Decimal("8000.0000")
        assert inv_je["requires_approval"] is True
        ar_origin_line_id = next(l["id"] for l in inv_je["lines"] if l["gl_account_id"] == ar_gl["id"])

        # D6: Stale rate (> 72h) rejected
        stale_r = maker_cli.post(
            "/api/v1/journals/recognize",
            headers=maker_hdrs,
            json={
                "client_id": str(client_id),
                "period_id": p_dec["id"],
                "journal_ref": "INV-STALE",
                "idempotency_key": f"rec-stale-{uuid.uuid4().hex[:8]}",
                "transaction_date": "2026-12-20",
                "description": "Stale spot rate test",
                "lines": [
                    {"gl_account_id": ar_gl["id"], "transaction_currency": "USD", "debit_amount": "10.0000"},
                    {"gl_account_id": rev_gl["id"], "transaction_currency": "USD", "credit_amount": "10.0000"},
                ],
            },
        )
        assert stale_r.status_code == 422

        # ── PHASE 6: Submit + SoD Approval & Posting ──
        assert maker_cli.post(
            f"/api/v1/journals/{inv_je['id']}/submit", headers=maker_hdrs, json={"notes": "Ready for review"}
        ).status_code == 200
        # Maker cannot approve/post (403 RBAC)
        assert maker_cli.post(
            f"/api/v1/journals/{inv_je['id']}/approve-and-post",
            headers=maker_hdrs,
            json={"decision_rationale": "Self approval blocked"},
        ).status_code == 403
        # Checker approves & posts
        post_r = checker_cli.post(
            f"/api/v1/journals/{inv_je['id']}/approve-and-post",
            headers=checker_hdrs,
            json={"decision_rationale": "Spot rate and invoice verified"},
        )
        assert post_r.status_code == 200, post_r.text
        assert post_r.json()["data"]["status"] == "posted"

        # Non-monetary historical item (PP&E) + Equity recognition (must NOT be revalued!)
        eq_je = maker_cli.post(
            "/api/v1/journals/recognize",
            headers=maker_hdrs,
            json={
                "client_id": str(client_id),
                "period_id": p_dec["id"],
                "journal_ref": "EQ-CAP-001",
                "idempotency_key": f"rec-eq-{uuid.uuid4().hex[:8]}",
                "transaction_date": "2026-12-10",
                "description": "Imported equipment contributed as equity",
                "lines": [
                    {"gl_account_id": ppe_gl["id"], "transaction_currency": "USD", "debit_amount": "50.0000"},
                    {"gl_account_id": eq_gl["id"], "transaction_currency": "USD", "credit_amount": "50.0000"},
                ],
            },
        ).json()["data"]
        assert eq_je["lines"][0]["historical_applied_rate"] == "80.000000000000"
        checker_cli.post(
            f"/api/v1/journals/{eq_je['id']}/approve-and-post",
            headers=checker_hdrs,
            json={"decision_rationale": "Approved equity contribution"},
        )

        # D3: Block revaluation if an unclassified account carries a foreign balance
        unc_je = maker_cli.post(
            "/api/v1/journals/recognize",
            headers=maker_hdrs,
            json={
                "client_id": str(client_id),
                "period_id": p_dec["id"],
                "journal_ref": "UNC-001",
                "idempotency_key": f"rec-unc-{uuid.uuid4().hex[:8]}",
                "transaction_date": "2026-12-10",
                "description": "Unclassified foreign advance",
                "lines": [
                    {"gl_account_id": unclass_gl["id"], "transaction_currency": "USD", "debit_amount": "10.0000"},
                    {"gl_account_id": rev_gl["id"], "transaction_currency": "USD", "credit_amount": "10.0000"},
                ],
            },
        ).json()["data"]
        checker_cli.post(
            f"/api/v1/journals/{unc_je['id']}/approve-and-post",
            headers=checker_hdrs,
            json={"decision_rationale": "Post before classification check"},
        )
        blocked_reval = maker_cli.post(
            "/api/v1/fx/revaluations",
            headers=maker_hdrs,
            json={
                "client_id": str(client_id),
                "period_id": p_dec["id"],
                "idempotency_key": f"reval-block-{uuid.uuid4().hex[:8]}",
            },
        )
        assert blocked_reval.status_code == 403 or blocked_reval.status_code == 422

        # Classify unclass_gl as non_monetary_historical (excluded from revaluation)
        assert checker_cli.patch(
            f"/api/v1/accounts/chart-of-accounts/{unclass_gl['id']}/classification",
            headers=checker_hdrs,
            json={
                "monetary_classification": "non_monetary_historical",
                "fx_revalue_enabled": False,
                "change_reason": "Prepaid advance is non-monetary per IAS 21.16",
            },
        ).status_code == 200

        # D9: Period close HARD-BLOCKED until revaluation is posted!
        close_blocked = checker_cli.post(
            f"/api/v1/periods/{p_dec['id']}/close",
            headers=checker_hdrs,
            json={"version": p_dec["version"]},
        )
        assert close_blocked.status_code == 403, close_blocked.text

        # ── PHASE 4: Period-End Monetary Revaluation (100 USD: 8000 -> 8500, delta = +500 INR P&L) ──
        reval_idem = f"reval-dec-{uuid.uuid4().hex[:8]}"
        reval_r = maker_cli.post(
            "/api/v1/fx/revaluations",
            headers=maker_hdrs,
            json={
                "client_id": str(client_id),
                "period_id": p_dec["id"],
                "idempotency_key": reval_idem,
            },
        )
        assert reval_r.status_code == 201, reval_r.text
        reval = reval_r.json()["data"]
        assert reval["status"] == "pending_approval"
        assert Decimal(reval["net_unrealized_fx_pnl"]) == Decimal("500.0000")
        assert Decimal(reval["net_unrealized_fx_oci"]) == Decimal("0.0000")
        assert len(reval["lines"]) == 1  # ONLY monetary AR, NOT non-monetary PPE/unclass_gl!

        # Approve & post revaluation
        reval_post = checker_cli.post(
            f"/api/v1/fx/revaluations/{reval['id']}/approve-and-post",
            headers=checker_hdrs,
            json={"decision_rationale": "Dec 31 closing rate confirmed"},
        )
        assert reval_post.status_code == 200, reval_post.text
        assert reval_post.json()["data"]["status"] == "posted"

        # Re-running revaluation at same rate yields ZERO delta (no duplicate FX gain/loss!)
        reval_2 = maker_cli.post(
            "/api/v1/fx/revaluations",
            headers=maker_hdrs,
            json={
                "client_id": str(client_id),
                "period_id": p_dec["id"],
                "idempotency_key": f"reval-dec-2-{uuid.uuid4().hex[:8]}",
            },
        )
        assert reval_2.status_code == 201, reval_2.text
        assert Decimal(reval_2.json()["data"]["net_unrealized_fx_pnl"]) == Decimal("0.0000")

        # ── PHASE 7: Non-Mutating Presentation Translation (INR -> EUR) ──
        trans_r = maker_cli.post(
            "/api/v1/reporting/translations",
            headers=maker_hdrs,
            json={
                "client_id": str(client_id),
                "period_id": p_dec["id"],
                "presentation_currency": "EUR",
                "rate_source": ecb_src,
                "idempotency_key": f"trans-eur-{uuid.uuid4().hex[:8]}",
            },
        )
        assert trans_r.status_code == 201, trans_r.text
        tr = trans_r.json()["data"]
        assert tr["presentation_currency"] == "EUR"
        # Balance sheet identity in presentation currency: A = L + E + NI + CTA
        assets = Decimal(tr["total_assets_presentation"])
        liab = Decimal(tr["total_liabilities_presentation"])
        eq = Decimal(tr["total_equity_presentation"])
        ni = Decimal(tr["net_income_presentation"])
        cta = Decimal(tr["cta_oci_amount"])
        assert assets == liab + eq + ni + cta

        # D9: Period close now SUCCEEDS after posted revaluation
        close_ok = checker_cli.post(
            f"/api/v1/periods/{p_dec['id']}/close",
            headers=checker_hdrs,
            json={"version": p_dec["version"]},
        )
        assert close_ok.status_code == 200, close_ok.text
        assert close_ok.json()["data"]["close_status"] == "closed"

        # ── PHASE 5: Partial + Final Settlement & Realized FX (no_reversal_cumulative basis) ──
        # AR 100 USD has carrying value 8500 INR (8000 orig + 500 reval).
        # Settle 40 USD at 86.00 INR -> cash 3440, derec 3400, realized FX gain = +40 INR
        s1 = maker_cli.post(
            "/api/v1/fx/settlements",
            headers=maker_hdrs,
            json={
                "client_id": str(client_id),
                "period_id": p_jan["id"],
                "origin_ledger_entry_id": ar_origin_line_id,
                "settlement_gl_account_id": cash_gl["id"],
                "settlement_date": "2027-01-15",
                "allocated_original_amount": "40.0000",
                "journal_ref": "SET-USD-40",
                "idempotency_key": f"set-40-{uuid.uuid4().hex[:8]}",
            },
        )
        assert s1.status_code == 201, s1.text
        s1_d = s1.json()["data"]
        assert Decimal(s1_d["derecognized_carrying_functional"]) == Decimal("3400.0000")
        assert Decimal(s1_d["settlement_functional_amount"]) == Decimal("3440.0000")
        assert Decimal(s1_d["realized_fx_diff_functional"]) == Decimal("40.0000")

        # Over-allocation (70 > remaining 60) rejected with 409
        over = maker_cli.post(
            "/api/v1/fx/settlements",
            headers=maker_hdrs,
            json={
                "client_id": str(client_id),
                "period_id": p_jan["id"],
                "origin_ledger_entry_id": ar_origin_line_id,
                "settlement_gl_account_id": cash_gl["id"],
                "settlement_date": "2027-01-15",
                "allocated_original_amount": "70.0000",
                "journal_ref": "SET-USD-OVER",
                "idempotency_key": f"set-over-{uuid.uuid4().hex[:8]}",
            },
        )
        assert over.status_code == 409

        # Final partial settlement: 60 USD -> cash 5160, derec 5100, realized FX gain = +60 INR
        s2 = maker_cli.post(
            "/api/v1/fx/settlements",
            headers=maker_hdrs,
            json={
                "client_id": str(client_id),
                "period_id": p_jan["id"],
                "origin_ledger_entry_id": ar_origin_line_id,
                "settlement_gl_account_id": cash_gl["id"],
                "settlement_date": "2027-01-15",
                "allocated_original_amount": "60.0000",
                "journal_ref": "SET-USD-60",
                "idempotency_key": f"set-60-{uuid.uuid4().hex[:8]}",
            },
        )
        assert s2.status_code == 201, s2.text
        s2_d = s2.json()["data"]
        assert Decimal(s2_d["derecognized_carrying_functional"]) == Decimal("5100.0000")
        assert Decimal(s2_d["realized_fx_diff_functional"]) == Decimal("60.0000")

        # Total allocations list returns 2 rows
        hist = maker_cli.get(f"/api/v1/fx/settlements/origin/{ar_origin_line_id}", headers=maker_hdrs)
        assert hist.status_code == 200
        assert len(hist.json()["data"]) == 2

        # ── PHASE 6: Reversal & Supersession in Open Period ──
        s1_je_id = s1_d["settlement_journal_entry_id"]
        assert checker_cli.post(
            f"/api/v1/journals/{s1_je_id}/approve-and-post",
            headers=checker_hdrs,
            json={"decision_rationale": "Cash receipt verified"},
        ).status_code == 200
        rev_r = checker_cli.post(
            f"/api/v1/journals/{s1_je_id}/reverse",
            headers=checker_hdrs,
            json={
                "reversal_date": "2027-01-16",
                "reversal_reason": "Reclassify receipt account",
                "idempotency_key": f"rev-s1-{uuid.uuid4().hex[:8]}",
            },
        )
        assert rev_r.status_code == 201, rev_r.text
        assert rev_r.json()["data"]["reverses_journal_entry_id"] == s1_je_id
        orig_after = checker_cli.get(f"/api/v1/journals/{s1_je_id}", headers=checker_hdrs).json()["data"]
        assert orig_after["status"] == "reversed"


def test_d8_rounding_plug_caps_d1_legacy_toggle_and_hyperinflation_guard(
    app_engine, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    app = _make_app(app_engine)
    pw = "StrongMc02bCaps!123"
    email = f"mc02b-caps-{uuid.uuid4().hex[:6]}@firm-a.test"
    _create_verified_user(
        app_session_factory, email=email, password=pw, firm_id=seeded_tenants.firm_a_id, role_id=ROLE_PARTNER
    )

    with TestClient(app) as cli:
        hdrs = _login(cli, email=email, password=pw, firm_id=seeded_tenants.firm_a_id)
        cid = uuid.UUID(
            cli.post(
                "/api/v1/clients",
                headers=hdrs,
                json={"client_code": f"D8-{uuid.uuid4().hex[:5]}", "legal_name": "Rounding Cap Co", "functional_currency": "USD"},
            ).json()["data"]["id"]
        )
        per = cli.post(
            "/api/v1/periods",
            headers=hdrs,
            json={"client_id": str(cid), "period_code": "2026-12", "period_name": "Dec 2026", "start_date": "2026-12-01", "end_date": "2026-12-31"},
        ).json()["data"]
        ar = _create_coa(cli, hdrs, cid, "1100", "AR", "asset", "debit", "USD", monetary_classification="monetary")
        rev = _create_coa(cli, hdrs, cid, "4100", "Rev", "revenue", "credit", "USD", monetary_classification="not_applicable")
        rnd = _create_coa(cli, hdrs, cid, "7900", "Rounding", "expense", "debit", "USD", fx_treatment_role="fx_rounding_variance")
        ecb_d8 = f"ECB-D8-{uuid.uuid4().hex[:6]}"
        _register_rate(cli, hdrs, "EUR", "USD", "1.00500000", ecb_d8, "spot", "2026-12-10T00:00:00Z")

        # 3-line split where 3 * (1.00 * 1.005 = 1.005 -> 1.01) = 3.03 vs (3.00 * 1.005 = 3.015 -> 3.02): residual = 0.01 USD!
        # With max_rounding_residual_abs = 0.00 -> REJECTED!
        cli.put(
            "/api/v1/fx/policies",
            headers=hdrs,
            json={
                "client_id": str(cid),
                "preferred_rate_source": ecb_d8,
                "allow_legacy_single_sided_posting": False,
                "max_rounding_residual_abs": "0.0000",
                "default_rounding_gl_account_id": rnd["id"],
                "hyperinflation_flag": True,
                "change_reason": "Test strict rounding cap, legacy off, IAS 29 guard",
            },
        )
        split_payload = {
            "client_id": str(cid),
            "period_id": per["id"],
            "journal_ref": "SPLIT-ROUND-1",
            "idempotency_key": f"split-r1-{uuid.uuid4().hex[:8]}",
            "transaction_date": "2026-12-10",
            "description": "3-way rounding test",
            "lines": [
                {"gl_account_id": ar["id"], "transaction_currency": "EUR", "debit_amount": "3.0000"},
                {"gl_account_id": rev["id"], "transaction_currency": "EUR", "credit_amount": "1.0000"},
                {"gl_account_id": rev["id"], "transaction_currency": "EUR", "credit_amount": "1.0000"},
                {"gl_account_id": rev["id"], "transaction_currency": "EUR", "credit_amount": "1.0000"},
            ],
        }
        assert cli.post("/api/v1/journals/recognize", headers=hdrs, json=split_payload).status_code == 422

        # Raise max_rounding_residual_abs to 0.05 -> SUCCEEDS with explicit is_rounding_plug=true line!
        cli.put(
            "/api/v1/fx/policies",
            headers=hdrs,
            json={
                "client_id": str(cid),
                "preferred_rate_source": ecb_d8,
                "allow_legacy_single_sided_posting": False,
                "max_rounding_residual_abs": "0.0500",
                "default_rounding_gl_account_id": rnd["id"],
                "hyperinflation_flag": True,
                "change_reason": "Permit up to 5 cents rounding plug",
            },
        )
        ok = cli.post("/api/v1/journals/recognize", headers=hdrs, json=split_payload)
        assert ok.status_code == 201, ok.text
        plug_lines = [l for l in ok.json()["data"]["lines"] if l["is_rounding_plug"]]
        assert len(plug_lines) == 1
        assert Decimal(plug_lines[0]["functional_debit_amount"]) == Decimal("0.0100")

        # Hyperinflation guard blocks automated presentation translation (IAS 21.42-43)
        hyp = cli.post(
            "/api/v1/reporting/translations",
            headers=hdrs,
            json={"client_id": str(cid), "period_id": per["id"], "idempotency_key": f"hyp-{uuid.uuid4().hex[:8]}"},
        )
        assert hyp.status_code == 403

        # D1: Legacy single-sided posting blocked when allow_legacy_single_sided_posting=False
        fa = cli.post(
            "/api/v1/accounts/financial-accounts",
            headers=hdrs,
            json={"client_id": str(cid), "gl_account_id": ar["id"], "account_name": "Main USD Bank", "account_kind": "bank", "currency": "USD"},
        ).json()["data"]
        tx = cli.post(
            "/api/v1/transactions",
            headers=hdrs,
            json={
                "client_id": str(cid), "period_id": per["id"], "financial_account_id": fa["id"],
                "source_system": "bank_statement", "external_transaction_ref": f"LEG-{uuid.uuid4().hex[:6]}",
                "idempotency_key": f"leg-{uuid.uuid4().hex[:8]}", "transaction_date": "2026-12-10",
                "direction": "debit", "amount": "25.0000", "currency": "USD", "description": "Legacy test",
            },
        ).json()["data"]
        blocked_leg = cli.post(
            f"/api/v1/transactions/{tx['id']}/post", headers=hdrs, json={"gl_account_id": ar["id"]}
        )
        assert blocked_leg.status_code == 403
        # With counter_gl_account_id, double-entry posting succeeds!
        ok_de = cli.post(
            f"/api/v1/transactions/{tx['id']}/post",
            headers=hdrs,
            json={"gl_account_id": ar["id"], "counter_gl_account_id": rev["id"]},
        )
        assert ok_de.status_code == 200, ok_de.text


def test_consolidation_abac_and_phase4_5_7_rls_grants(
    migrator_engine, app_engine, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    # Verify FORCE RLS + REVOKE DELETE across all Phase 4/5/7 tables
    with migrator_engine.connect() as conn:
        for t in (
            "fx_revaluation_runs",
            "fx_revaluation_lines",
            "settlement_allocations",
            "presentation_translation_runs",
            "presentation_translation_lines",
        ):
            rls, force = conn.execute(
                text(
                    "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                    "WHERE relnamespace = 'public'::regnamespace AND relname = :t"
                ),
                {"t": t},
            ).one()
            assert (rls, force) == (True, True), f"FORCE RLS missing on {t}"
            can_del = conn.execute(
                text("SELECT has_table_privilege('clientvault_app', :t, 'DELETE')"),
                {"t": t},
            ).scalar_one()
            assert can_del is False

    app = _make_app(app_engine)
    pw = "StrongMc02bCons!123"
    partner_email = f"mc02b-cp-{uuid.uuid4().hex[:6]}@firm-a.test"
    senior_email = f"mc02b-cs-{uuid.uuid4().hex[:6]}@firm-a.test"
    _create_verified_user(app_session_factory, email=partner_email, password=pw, firm_id=seeded_tenants.firm_a_id, role_id=ROLE_PARTNER)
    _, senior_mem_id = _create_verified_user(app_session_factory, email=senior_email, password=pw, firm_id=seeded_tenants.firm_a_id, role_id=ROLE_SENIOR)

    with TestClient(app) as p_cli, TestClient(app) as s_cli:
        p_hdrs = _login(p_cli, email=partner_email, password=pw, firm_id=seeded_tenants.firm_a_id)
        s_hdrs = _login(s_cli, email=senior_email, password=pw, firm_id=seeded_tenants.firm_a_id)
        c1 = uuid.UUID(p_cli.post("/api/v1/clients", headers=p_hdrs, json={"client_code": f"CON1-{uuid.uuid4().hex[:4]}", "legal_name": "Entity One", "functional_currency": "INR"}).json()["data"]["id"])
        c2 = uuid.UUID(p_cli.post("/api/v1/clients", headers=p_hdrs, json={"client_code": f"CON2-{uuid.uuid4().hex[:4]}", "legal_name": "Entity Two", "functional_currency": "INR"}).json()["data"]["id"])
        p1 = p_cli.post("/api/v1/periods", headers=p_hdrs, json={"client_id": str(c1), "period_code": "2026-12", "period_name": "Dec 26", "start_date": "2026-12-01", "end_date": "2026-12-31"}).json()["data"]["id"]
        p2 = p_cli.post("/api/v1/periods", headers=p_hdrs, json={"client_id": str(c2), "period_code": "2026-12", "period_name": "Dec 26", "start_date": "2026-12-01", "end_date": "2026-12-31"}).json()["data"]["id"]

        # Grant senior access ONLY to c1
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.add(ClientAccessGrant(firm_id=seeded_tenants.firm_a_id, membership_id=senior_mem_id, client_id=c1, access_level="read", granted_by_membership_id=seeded_tenants.admin_membership_a_id))

        # Consolidation spanning c1 + c2 MUST fail closed (403) for senior lacking c2 grant!
        denied = s_cli.post(
            "/api/v1/reporting/consolidations",
            headers=s_hdrs,
            json={
                "entity_periods": [
                    {"client_id": str(c1), "period_id": p1},
                    {"client_id": str(c2), "period_id": p2},
                ],
                "idempotency_key": f"cons-deny-{uuid.uuid4().hex[:8]}",
            },
        )
        assert denied.status_code == 403

        # Partner with full access succeeds!
        allowed = p_cli.post(
            "/api/v1/reporting/consolidations",
            headers=p_hdrs,
            json={
                "entity_periods": [
                    {"client_id": str(c1), "period_id": p1},
                    {"client_id": str(c2), "period_id": p2},
                ],
                "idempotency_key": f"cons-ok-{uuid.uuid4().hex[:8]}",
            },
        )
        assert allowed.status_code == 201, allowed.text
        assert len(allowed.json()["data"]["entity_runs"]) == 2


def test_auto_reverse_settlement_basis_net_investment_oci_supersede_and_concurrency(
    app_engine, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    app = _make_app(app_engine)
    pw = "StrongMc02bEdge!123"
    maker_email = f"mc02b-em-{uuid.uuid4().hex[:6]}@firm-a.test"
    checker_email = f"mc02b-ec-{uuid.uuid4().hex[:6]}@firm-a.test"
    _create_verified_user(app_session_factory, email=maker_email, password=pw, firm_id=seeded_tenants.firm_a_id, role_id=ROLE_SENIOR)
    _create_verified_user(app_session_factory, email=checker_email, password=pw, firm_id=seeded_tenants.firm_a_id, role_id=ROLE_PARTNER)

    with TestClient(app) as m_cli, TestClient(app) as c_cli:
        m_hdrs = _login(m_cli, email=maker_email, password=pw, firm_id=seeded_tenants.firm_a_id)
        c_hdrs = _login(c_cli, email=checker_email, password=pw, firm_id=seeded_tenants.firm_a_id)

        cid = uuid.UUID(
            c_cli.post(
                "/api/v1/clients",
                headers=c_hdrs,
                json={"client_code": f"AR-{uuid.uuid4().hex[:5]}", "legal_name": "AutoReverse Ltd", "functional_currency": "INR"},
            ).json()["data"]["id"]
        )
        p_dec = c_cli.post("/api/v1/periods", headers=c_hdrs, json={"client_id": str(cid), "period_code": "2026-12", "period_name": "Dec 26", "start_date": "2026-12-01", "end_date": "2026-12-31"}).json()["data"]
        p_jan = c_cli.post("/api/v1/periods", headers=c_hdrs, json={"client_id": str(cid), "period_code": "2027-01", "period_name": "Jan 27", "start_date": "2027-01-01", "end_date": "2027-01-31"}).json()["data"]

        ar_gl = _create_coa(c_cli, c_hdrs, cid, "1200", "AR", "asset", "debit", "INR", monetary_classification="monetary", fx_revalue_enabled=True)
        netinv_gl = _create_coa(c_cli, c_hdrs, cid, "1800", "NetInv Loan", "asset", "debit", "INR", monetary_classification="monetary", fx_revalue_enabled=True, is_net_investment_item=True)
        cash_gl = _create_coa(c_cli, c_hdrs, cid, "1010", "Cash INR", "asset", "debit", "INR", monetary_classification="monetary")
        rev_gl = _create_coa(c_cli, c_hdrs, cid, "4000", "Revenue", "revenue", "credit", "INR", monetary_classification="not_applicable")
        eq_gl = _create_coa(c_cli, c_hdrs, cid, "3000", "Equity", "equity", "credit", "INR", monetary_classification="non_monetary_historical", historical_rate_tracking=True)
        unrel_gl = _create_coa(c_cli, c_hdrs, cid, "7100", "Unrealized FX P&L", "revenue", "credit", "INR", fx_treatment_role="unrealized_gain_loss")
        oci_gl = _create_coa(c_cli, c_hdrs, cid, "3500", "OCI Net Inv Reserve", "equity", "credit", "INR", fx_treatment_role="oci_fx_non_monetary")
        rel_gl = _create_coa(c_cli, c_hdrs, cid, "7200", "Realized FX P&L", "revenue", "credit", "INR", fx_treatment_role="realized_gain_loss")

        rbi_ar = f"RBI-AR-{uuid.uuid4().hex[:6]}"
        c_cli.put(
            "/api/v1/fx/policies",
            headers=c_hdrs,
            json={
                "client_id": str(cid),
                "revaluation_reversal_policy": "auto_reverse_next_period",
                "non_monetary_fx_oci_enabled": True,
                "preferred_rate_source": rbi_ar,
                "auto_post_requires_approval": True,
                "default_unrealized_fx_gl_account_id": unrel_gl["id"],
                "default_oci_non_monetary_gl_account_id": oci_gl["id"],
                "default_realized_fx_gl_account_id": rel_gl["id"],
                "change_reason": "Enable auto-reverse and net-investment OCI policy",
            },
        )
        _register_rate(c_cli, c_hdrs, "USD", "INR", "80.00000000", rbi_ar, "spot", "2026-12-10T00:00:00Z")
        _register_rate(c_cli, c_hdrs, "USD", "INR", "85.00000000", rbi_ar, "closing", "2026-12-31T12:00:00Z")
        _register_rate(c_cli, c_hdrs, "USD", "INR", "86.00000000", rbi_ar, "spot", "2027-01-15T12:00:00Z")
        _register_rate(c_cli, c_hdrs, "INR", "USD", "0.01176471", rbi_ar, "closing", "2026-12-31T12:00:00Z")
        _register_rate(c_cli, c_hdrs, "INR", "USD", "0.01250000", rbi_ar, "spot", "2026-12-10T12:00:00Z")

        # Recognize 100 USD AR (P&L monetary) + 50 USD net-investment loan (OCI monetary per IAS 21.32)
        je_ar = m_cli.post(
            "/api/v1/journals/recognize", headers=m_hdrs,
            json={
                "client_id": str(cid), "period_id": p_dec["id"], "journal_ref": "AR-100",
                "idempotency_key": f"ar-{uuid.uuid4().hex[:8]}", "transaction_date": "2026-12-10",
                "description": "AR USD 100",
                "lines": [
                    {"gl_account_id": ar_gl["id"], "transaction_currency": "USD", "debit_amount": "100.0000"},
                    {"gl_account_id": rev_gl["id"], "transaction_currency": "USD", "credit_amount": "100.0000"},
                ],
            },
        ).json()["data"]
        ar_line_id = next(l["id"] for l in je_ar["lines"] if l["gl_account_id"] == ar_gl["id"])
        c_cli.post(f"/api/v1/journals/{je_ar['id']}/approve-and-post", headers=c_hdrs, json={"decision_rationale": "Approved"})

        je_ni = m_cli.post(
            "/api/v1/journals/recognize", headers=m_hdrs,
            json={
                "client_id": str(cid), "period_id": p_dec["id"], "journal_ref": "NI-50",
                "idempotency_key": f"ni-{uuid.uuid4().hex[:8]}", "transaction_date": "2026-12-10",
                "description": "Net investment loan USD 50",
                "lines": [
                    {"gl_account_id": netinv_gl["id"], "transaction_currency": "USD", "debit_amount": "50.0000"},
                    {"gl_account_id": eq_gl["id"], "transaction_currency": "USD", "credit_amount": "50.0000"},
                ],
            },
        ).json()["data"]
        c_cli.post(f"/api/v1/journals/{je_ni['id']}/approve-and-post", headers=c_hdrs, json={"decision_rationale": "Approved"})

        # Dec 31 revaluation: AR delta = +500 P&L, NetInv delta = +250 OCI!
        rev_run = m_cli.post(
            "/api/v1/fx/revaluations", headers=m_hdrs,
            json={"client_id": str(cid), "period_id": p_dec["id"], "idempotency_key": f"rv-{uuid.uuid4().hex[:8]}"},
        ).json()["data"]
        assert Decimal(rev_run["net_unrealized_fx_pnl"]) == Decimal("500.0000")
        assert Decimal(rev_run["net_unrealized_fx_oci"]) == Decimal("250.0000")
        ap_r = c_cli.post(f"/api/v1/fx/revaluations/{rev_run['id']}/approve-and-post", headers=c_hdrs, json={"decision_rationale": "Approved Dec 31 revaluation"})
        assert ap_r.status_code == 200, ap_r.text

        # Reverse revaluation into Jan 2027 (D4 auto_reverse_next_period)
        rev_done = c_cli.post(
            f"/api/v1/fx/revaluations/{rev_run['id']}/reverse", headers=c_hdrs,
            json={"next_period_id": p_jan["id"], "reversal_date": "2027-01-01", "idempotency_key": f"rvr-{uuid.uuid4().hex[:8]}"},
        )
        assert rev_done.status_code == 200, rev_done.text
        assert rev_done.json()["data"]["status"] == "reversed"

        # Duplicate reversal blocked with 409
        assert c_cli.post(
            f"/api/v1/fx/revaluations/{rev_run['id']}/reverse", headers=c_hdrs,
            json={"next_period_id": p_jan["id"], "reversal_date": "2027-01-01", "idempotency_key": f"rvr2-{uuid.uuid4().hex[:8]}"},
        ).status_code == 409

        # Concurrent settlement race: two 60 USD settlements against 100 USD AR -> exactly one 201, one 409!
        def _attempt_settle(tag: str) -> int:
            with TestClient(app) as tc:
                hdrs = _login(tc, email=maker_email, password=pw, firm_id=seeded_tenants.firm_a_id)
                r = tc.post(
                    "/api/v1/fx/settlements",
                    headers=hdrs,
                    json={
                        "client_id": str(cid),
                        "period_id": p_jan["id"],
                        "origin_ledger_entry_id": ar_line_id,
                        "settlement_gl_account_id": cash_gl["id"],
                        "settlement_date": "2027-01-15",
                        "allocated_original_amount": "60.0000",
                        "journal_ref": f"RACE-{tag}",
                        "idempotency_key": f"race-{tag}-{uuid.uuid4().hex[:6]}",
                    },
                )
                if r.status_code == 201:
                    d = r.json()["data"]
                    # auto_reverse_next_period basis: 60% of ORIGINAL 8000 = 4800 (NOT 5100!)
                    # 60 * 86 = 5160 -> realized FX gain = +360 INR!
                    assert Decimal(d["derecognized_carrying_functional"]) == Decimal("4800.0000")
                    assert Decimal(d["realized_fx_diff_functional"]) == Decimal("360.0000")
                return r.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = sorted(pool.map(_attempt_settle, ("A", "B")))
        assert codes == [201, 409], f"Expected [201, 409], got {codes}"

        # Supersede posted journal (append-only reversal + replacement draft)
        sup_r = c_cli.post(
            f"/api/v1/journals/{je_ni['id']}/supersede", headers=c_hdrs,
            json={
                "reversal_date": "2027-01-15",
                "reason": "Correct loan date classification",
                "idempotency_key": f"sup-{uuid.uuid4().hex[:8]}",
                "replacement": {
                    "client_id": str(cid), "period_id": p_jan["id"], "journal_ref": "NI-50-REPL",
                    "idempotency_key": f"ni-repl-{uuid.uuid4().hex[:8]}", "transaction_date": "2027-01-15",
                    "description": "Replacement net investment entry",
                    "lines": [
                        {"gl_account_id": netinv_gl["id"], "transaction_currency": "USD", "debit_amount": "50.0000"},
                        {"gl_account_id": eq_gl["id"], "transaction_currency": "USD", "credit_amount": "50.0000"},
                    ],
                },
            },
        )
        assert sup_r.status_code == 201, sup_r.text
        assert sup_r.json()["data"]["replacement_journal"]["supersedes_journal_entry_id"] == je_ni["id"]
        assert c_cli.get(f"/api/v1/journals/{je_ni['id']}", headers=c_hdrs).json()["data"]["status"] == "superseded"

        # Negative / zero amount rejected cleanly (422)
        assert m_cli.post(
            "/api/v1/fx/settlements", headers=m_hdrs,
            json={
                "client_id": str(cid), "period_id": p_jan["id"], "origin_ledger_entry_id": ar_line_id,
                "settlement_gl_account_id": cash_gl["id"], "settlement_date": "2027-01-15",
                "allocated_original_amount": "0.0000", "journal_ref": "ZERO",
                "idempotency_key": f"zero-{uuid.uuid4().hex[:8]}",
            },
        ).status_code == 422

        # Presentation translation using transaction_date method (spot rate per entry date!)
        tr_td = m_cli.post(
            "/api/v1/reporting/translations", headers=m_hdrs,
            json={
                "client_id": str(cid), "period_id": p_dec["id"], "presentation_currency": "USD",
                "income_expense_method": "transaction_date", "rate_source": rbi_ar,
                "idempotency_key": f"tr-td-{uuid.uuid4().hex[:8]}",
            },
        )
        assert tr_td.status_code == 201, tr_td.text
        assert tr_td.json()["data"]["income_expense_method"] == "transaction_date"

