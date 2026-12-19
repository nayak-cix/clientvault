"""Workstreams A–D regression & security hardening tests (IAS 21 audit fixes, DEF-004 legacy ABAC, MC-02C FX-AUD-005..015, Phase 6 security headers/limits)."""

from __future__ import annotations

import base64
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.ai.extraction import _extract_currency, _parse_decimal
from app.ai.ocr import OcrNormalizedDocument, OcrPage, OcrTextBlock
from app.core.config import AppSettings
from app.core.currencies import validate_currency_code
from app.db.models.rag import ClientAccessGrant
from app.db.session import tenant_session
from app.main import create_app
from app.observability.tracing import sanitize_trace_payload
from tests.conftest import SeededTenants
from tests.test_phase3_auth_and_sessions import _create_verified_user
from tests.test_phase4_transactions_and_documents import _login

ROLE_PARTNER = uuid.UUID("10000000-0000-4000-8000-000000000002")
ROLE_SENIOR = uuid.UUID("10000000-0000-4000-8000-000000000003")


def _make_app(app_engine):
    mfa_key = base64.urlsafe_b64encode(b"wsad-hardening-mfa-key-32-bytes0").decode("ascii")
    settings = AppSettings(
        env="test",
        database_url=SecretStr(app_engine.url.render_as_string(hide_password=False)),
        argon2_time_cost=1,
        argon2_memory_cost_kib=16384,
        argon2_parallelism=1,
        session_cookie_secure=False,
        mfa_encryption_key=SecretStr(mfa_key),
        cors_origins=["https://app.clientvault.example"],
    )
    return create_app(settings, engine_override=app_engine)


def test_workstream_c_unit_iso_replacements_tracing_redaction_and_ocr_symbols() -> None:
    # FX-AUD-008: Modern ISO-4217 replacements exist and validate
    for code in ("BYN", "MRU", "RUB", "STN", "VES", "ZMW"):
        assert validate_currency_code(code).code == code

    # FX-AUD-010: Trace redaction masks float values and monetary dict keys
    sanitized = sanitize_trace_payload(
        {
            "amount": 1234.56,
            "exchange_rate": "84.50000000",
            "converted_amount": Decimal("8450.00"),
            "variance_amount": 0.01,
            "nested_float": 99.95,
            "confidence": 0.92,
            "prompt_tokens": 120,
            "account_type": "asset",
        }
    )
    assert sanitized["amount"] == "[REDACTED]"
    assert sanitized["exchange_rate"] == "[REDACTED]"
    assert sanitized["converted_amount"] == "[REDACTED]"
    assert sanitized["variance_amount"] == "[REDACTED]"
    assert sanitized["nested_float"] == "[REDACTED_FLOAT]"
    assert sanitized["confidence"] == 0.92
    assert sanitized["prompt_tokens"] == 120
    assert sanitized["account_type"] == "asset"

    # FX-AUD-011: Unambiguous currency symbol extraction
    for text_sample, expected_iso in (
        ("Total Due: €1,250.00", "EUR"),
        ("Invoice Amount ₹45,000.00", "INR"),
        ("Balance £900.50", "GBP"),
        ("Subtotal CA$320.00", "CAD"),
        ("Amount Rs. 1,500", "INR"),
    ):
        doc = OcrNormalizedDocument(
            provider_name="test",
            provider_version="1.0",
            status="completed",
            page_count=1,
            average_confidence=Decimal("0.9900"),
            raw_text=text_sample,
            raw_text_hash="0" * 64,
            pages=[
                OcrPage(
                    page_number=1,
                    raw_text=text_sample,
                    blocks=[OcrTextBlock(page_number=1, text=text_sample, confidence=Decimal("0.9900"))],
                )
            ],
            warnings=[],
            processing_ms=1,
        )
        cur, _, _ = _extract_currency(doc)
        assert cur == expected_iso, f"Expected {expected_iso} for {text_sample!r}, got {cur!r}"

    # FX-AUD-011: Unambiguous European dot-thousands + comma-decimal parsing
    assert _parse_decimal("1.250,00") == Decimal("1250.0000")
    assert _parse_decimal("€1.234.567,89") == Decimal("1234567.8900")
    assert _parse_decimal("-EUR 12.345,67") == Decimal("-12345.6700")
    assert _parse_decimal("(1.500,25)") == Decimal("-1500.2500")
    # Ambiguous/malformed strings remain strictly rejected
    assert _parse_decimal("1,23") is None
    assert _parse_decimal("1.2.3") is None


def test_workstream_a_and_c_ias21_audit_fixes_and_fx_integrity(
    app_engine, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    app = _make_app(app_engine)
    pw = "StrongWsACPass!123"
    maker_email = f"wsac-m-{uuid.uuid4().hex[:6]}@firm-a.test"
    checker_email = f"wsac-c-{uuid.uuid4().hex[:6]}@firm-a.test"
    _create_verified_user(app_session_factory, email=maker_email, password=pw, firm_id=seeded_tenants.firm_a_id, role_id=ROLE_SENIOR)
    _create_verified_user(app_session_factory, email=checker_email, password=pw, firm_id=seeded_tenants.firm_a_id, role_id=ROLE_PARTNER)

    with TestClient(app) as m_cli, TestClient(app) as c_cli:
        m_hdrs = _login(m_cli, email=maker_email, password=pw, firm_id=seeded_tenants.firm_a_id)
        c_hdrs = _login(c_cli, email=checker_email, password=pw, firm_id=seeded_tenants.firm_a_id)

        cid = uuid.UUID(
            c_cli.post(
                "/api/v1/clients",
                headers=c_hdrs,
                json={"client_code": f"WSA-{uuid.uuid4().hex[:5]}", "legal_name": "Audit Fix Entity", "functional_currency": "INR"},
            ).json()["data"]["id"]
        )
        p_dec = c_cli.post("/api/v1/periods", headers=c_hdrs, json={"client_id": str(cid), "period_code": "2026-12", "period_name": "Dec 26", "start_date": "2026-12-01", "end_date": "2026-12-31"}).json()["data"]
        p_jan = c_cli.post("/api/v1/periods", headers=c_hdrs, json={"client_id": str(cid), "period_code": "2027-01", "period_name": "Jan 27", "start_date": "2027-01-01", "end_date": "2027-01-31"}).json()["data"]

        ar_gl = c_cli.post("/api/v1/accounts/chart-of-accounts", headers=c_hdrs, json={"client_id": str(cid), "account_code": "1200", "account_name": "AR", "account_type": "asset", "normal_balance": "debit", "currency": "INR", "monetary_classification": "monetary", "fx_revalue_enabled": True}).json()["data"]
        cash_gl = c_cli.post("/api/v1/accounts/chart-of-accounts", headers=c_hdrs, json={"client_id": str(cid), "account_code": "1010", "account_name": "Cash", "account_type": "asset", "normal_balance": "debit", "currency": "INR", "monetary_classification": "monetary"}).json()["data"]
        ppe_gl = c_cli.post("/api/v1/accounts/chart-of-accounts", headers=c_hdrs, json={"client_id": str(cid), "account_code": "1500", "account_name": "PPE", "account_type": "asset", "normal_balance": "debit", "currency": "INR", "monetary_classification": "non_monetary_historical"}).json()["data"]
        rev_gl = c_cli.post("/api/v1/accounts/chart-of-accounts", headers=c_hdrs, json={"client_id": str(cid), "account_code": "4000", "account_name": "Rev", "account_type": "revenue", "normal_balance": "credit", "currency": "INR", "monetary_classification": "not_applicable"}).json()["data"]
        unrel_gl = c_cli.post("/api/v1/accounts/chart-of-accounts", headers=c_hdrs, json={"client_id": str(cid), "account_code": "7100", "account_name": "Unrel", "account_type": "revenue", "normal_balance": "credit", "currency": "INR", "fx_treatment_role": "unrealized_gain_loss"}).json()["data"]
        rel_gl = c_cli.post("/api/v1/accounts/chart-of-accounts", headers=c_hdrs, json={"client_id": str(cid), "account_code": "7200", "account_name": "Rel", "account_type": "revenue", "normal_balance": "credit", "currency": "INR", "fx_treatment_role": "realized_gain_loss"}).json()["data"]

        src = f"WSAC-{uuid.uuid4().hex[:6]}"
        bad_src = f"BADR-{uuid.uuid4().hex[:6]}"
        c_cli.put(
            "/api/v1/fx/policies",
            headers=c_hdrs,
            json={
                "client_id": str(cid),
                "revaluation_reversal_policy": "no_reversal_cumulative",
                "preferred_rate_source": src,
                "default_unrealized_fx_gl_account_id": unrel_gl["id"],
                "default_realized_fx_gl_account_id": rel_gl["id"],
                "change_reason": "Configure Workstream A audit test policy",
            },
        )
        r_spot = c_cli.post("/api/v1/fx/rates", headers=c_hdrs, json={"from_currency": "USD", "to_currency": "INR", "exchange_rate": "80.00000000", "rate_source": src, "rate_type": "spot", "effective_at": "2026-12-10T00:00:00Z"}).json()["data"]
        c_cli.post("/api/v1/fx/rates", headers=c_hdrs, json={"from_currency": "USD", "to_currency": "INR", "exchange_rate": "85.00000000", "rate_source": src, "rate_type": "closing", "effective_at": "2026-12-31T12:00:00Z"})
        c_cli.post("/api/v1/fx/rates", headers=c_hdrs, json={"from_currency": "USD", "to_currency": "INR", "exchange_rate": "86.00000000", "rate_source": src, "rate_type": "spot", "effective_at": "2027-01-15T12:00:00Z"})
        jpy_eur = c_cli.post("/api/v1/fx/rates", headers=c_hdrs, json={"from_currency": "JPY", "to_currency": "EUR", "exchange_rate": "0.00610000", "rate_source": src, "rate_type": "spot", "effective_at": "2026-12-10T00:00:00Z"}).json()["data"]

        # FX-AUD-005: Conflicting simultaneous reciprocal quotes rejected with 409!
        c_cli.post("/api/v1/fx/rates", headers=c_hdrs, json={"from_currency": "GBP", "to_currency": "USD", "exchange_rate": "1.25000000", "rate_source": bad_src, "rate_type": "spot", "effective_at": "2026-12-10T00:00:00Z"})
        c_cli.post("/api/v1/fx/rates", headers=c_hdrs, json={"from_currency": "USD", "to_currency": "GBP", "exchange_rate": "1.25000000", "rate_source": bad_src, "rate_type": "spot", "effective_at": "2026-12-10T00:00:00Z"})
        conflict_q = c_cli.post("/api/v1/fx/convert", headers=c_hdrs, json={"amount": "100.00", "from_currency": "GBP", "to_currency": "USD", "rate_source": bad_src, "rate_type": "spot", "as_of": "2026-12-10T12:00:00Z"})
        assert conflict_q.status_code == 409, conflict_q.text

        # IAS21-AUD-008: Draft journal rejects mismatched fx_rate_id currency pair (JPY->EUR on USD->INR)
        bad_pair = m_cli.post(
            "/api/v1/journals",
            headers=m_hdrs,
            json={
                "client_id": str(cid), "period_id": p_dec["id"], "journal_ref": "BAD-PAIR",
                "idempotency_key": f"bp-{uuid.uuid4().hex[:8]}", "entry_date": "2026-12-10",
                "description": "Mismatched rate pair",
                "lines": [
                    {"gl_account_id": ar_gl["id"], "transaction_currency": "USD", "transaction_debit_amount": "10.0000", "functional_debit_amount": "800.0000", "fx_rate_id": jpy_eur["id"], "applied_rate": "80.000000000000", "conversion_direction": "direct", "rate_source": src, "rate_type": "spot", "rate_effective_at": "2026-12-10T00:00:00Z"},
                    {"gl_account_id": rev_gl["id"], "transaction_currency": "USD", "transaction_credit_amount": "10.0000", "functional_credit_amount": "800.0000", "fx_rate_id": r_spot["id"], "applied_rate": "80.000000000000", "conversion_direction": "direct", "rate_source": src, "rate_type": "spot", "rate_effective_at": "2026-12-10T00:00:00Z"},
                ],
            },
        )
        assert bad_pair.status_code == 422, bad_pair.text

        # IAS21-AUD-001: Two 100 USD invoices in same AR GL account, revalued together by +1000 INR -> settling INV-1 derecognizes 8500 (NOT 9000!)
        inv_lines = []
        inv_jes = []
        for idx in (1, 2):
            je = m_cli.post(
                "/api/v1/journals/recognize", headers=m_hdrs,
                json={
                    "client_id": str(cid), "period_id": p_dec["id"], "journal_ref": f"MULTI-INV-{idx}",
                    "idempotency_key": f"mi-{idx}-{uuid.uuid4().hex[:6]}", "transaction_date": "2026-12-10",
                    "description": f"Invoice {idx}",
                    "lines": [
                        {"gl_account_id": ar_gl["id"], "transaction_currency": "USD", "debit_amount": "100.0000"},
                        {"gl_account_id": rev_gl["id"], "transaction_currency": "USD", "credit_amount": "100.0000"},
                    ],
                },
            ).json()["data"]
            c_cli.post(f"/api/v1/journals/{je['id']}/approve-and-post", headers=c_hdrs, json={"decision_rationale": "Posted invoice"})
            inv_jes.append(je)
            inv_lines.append(next(l["id"] for l in je["lines"] if l["gl_account_id"] == ar_gl["id"]))

        # IAS21-AUD-003: Non-monetary PPE line cannot be settled via FX monetary settlement
        ppe_je = m_cli.post(
            "/api/v1/journals/recognize", headers=m_hdrs,
            json={
                "client_id": str(cid), "period_id": p_dec["id"], "journal_ref": "PPE-NM",
                "idempotency_key": f"ppe-{uuid.uuid4().hex[:6]}", "transaction_date": "2026-12-10",
                "description": "PPE asset",
                "lines": [
                    {"gl_account_id": ppe_gl["id"], "transaction_currency": "USD", "debit_amount": "20.0000"},
                    {"gl_account_id": rev_gl["id"], "transaction_currency": "USD", "credit_amount": "20.0000"},
                ],
            },
        ).json()["data"]
        c_cli.post(f"/api/v1/journals/{ppe_je['id']}/approve-and-post", headers=c_hdrs, json={"decision_rationale": "Posted PPE"})
        ppe_line_id = next(l["id"] for l in ppe_je["lines"] if l["gl_account_id"] == ppe_gl["id"])
        assert m_cli.post(
            "/api/v1/fx/settlements", headers=m_hdrs,
            json={
                "client_id": str(cid), "period_id": p_jan["id"], "origin_ledger_entry_id": ppe_line_id,
                "settlement_gl_account_id": cash_gl["id"], "settlement_date": "2027-01-15",
                "allocated_original_amount": "20.0000", "journal_ref": "BAD-NM-SET",
                "idempotency_key": f"bnm-{uuid.uuid4().hex[:6]}",
            },
        ).status_code == 403

        # Revalue Dec 31: 200 USD -> +1000 INR total unrealized gain
        rv = m_cli.post("/api/v1/fx/revaluations", headers=m_hdrs, json={"client_id": str(cid), "period_id": p_dec["id"], "idempotency_key": f"rv-{uuid.uuid4().hex[:6]}"}).json()["data"]
        assert Decimal(rv["net_unrealized_fx_pnl"]) == Decimal("1000.0000")

        # IAS21-AUD-005: Stacking a second pending revaluation run for same period blocked (409)
        dup_rv = m_cli.post("/api/v1/fx/revaluations", headers=m_hdrs, json={"client_id": str(cid), "period_id": p_dec["id"], "idempotency_key": f"rv2-{uuid.uuid4().hex[:6]}"})
        assert dup_rv.status_code == 409

        c_cli.post(f"/api/v1/fx/revaluations/{rv['id']}/approve-and-post", headers=c_hdrs, json={"decision_rationale": "Approved Dec 31 closing"})

        # Settle INV-1 (100 USD at 86 INR): pro-rated carrying = 8000 + 500 = 8500 INR -> realized FX = +100 INR!
        s1 = m_cli.post(
            "/api/v1/fx/settlements", headers=m_hdrs,
            json={
                "client_id": str(cid), "period_id": p_jan["id"], "origin_ledger_entry_id": inv_lines[0],
                "settlement_gl_account_id": cash_gl["id"], "settlement_date": "2027-01-15",
                "allocated_original_amount": "100.0000", "journal_ref": "SET-MI-1",
                "idempotency_key": f"smi1-{uuid.uuid4().hex[:6]}",
            },
        )
        assert s1.status_code == 201, s1.text
        assert Decimal(s1.json()["data"]["derecognized_carrying_functional"]) == Decimal("8500.0000")
        assert Decimal(s1.json()["data"]["realized_fx_diff_functional"]) == Decimal("100.0000")

        # IAS21-AUD-009: Cannot reverse INV-1 while active settlement references it!
        assert c_cli.post(
            f"/api/v1/journals/{inv_jes[0]['id']}/reverse", headers=c_hdrs,
            json={"reversal_period_id": p_jan["id"], "reversal_date": "2027-01-16", "reversal_reason": "Blocked origin reversal", "idempotency_key": f"blk-{uuid.uuid4().hex[:6]}"},
        ).status_code == 409

        # IAS21-AUD-002: Reverse settlement -> INV-1 re-opens for re-settlement!
        s1_je = s1.json()["data"]["settlement_journal_entry_id"]
        c_cli.post(f"/api/v1/journals/{s1_je}/approve-and-post", headers=c_hdrs, json={"decision_rationale": "Posted settlement"})
        assert c_cli.post(
            f"/api/v1/journals/{s1_je}/reverse", headers=c_hdrs,
            json={"reversal_period_id": p_jan["id"], "reversal_date": "2027-01-16", "reversal_reason": "Reverse bank error", "idempotency_key": f"rset-{uuid.uuid4().hex[:6]}"},
        ).status_code == 201
        re_set = m_cli.post(
            "/api/v1/fx/settlements", headers=m_hdrs,
            json={
                "client_id": str(cid), "period_id": p_jan["id"], "origin_ledger_entry_id": inv_lines[0],
                "settlement_gl_account_id": cash_gl["id"], "settlement_date": "2027-01-17",
                "allocated_original_amount": "100.0000", "journal_ref": "SET-MI-1-RE",
                "idempotency_key": f"smi1re-{uuid.uuid4().hex[:6]}",
            },
        )
        assert re_set.status_code == 201, re_set.text


def test_workstream_b_def004_legacy_abac_and_phase6_security_headers(
    app_engine, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    app = _make_app(app_engine)
    pw = "StrongDef004Pass!123"
    partner_email = f"def004-p-{uuid.uuid4().hex[:6]}@firm-a.test"
    senior_email = f"def004-s-{uuid.uuid4().hex[:6]}@firm-a.test"
    _create_verified_user(app_session_factory, email=partner_email, password=pw, firm_id=seeded_tenants.firm_a_id, role_id=ROLE_PARTNER)
    _, senior_mem = _create_verified_user(app_session_factory, email=senior_email, password=pw, firm_id=seeded_tenants.firm_a_id, role_id=ROLE_SENIOR)

    with TestClient(app) as p_cli, TestClient(app) as s_cli:
        p_hdrs = _login(p_cli, email=partner_email, password=pw, firm_id=seeded_tenants.firm_a_id)
        s_hdrs = _login(s_cli, email=senior_email, password=pw, firm_id=seeded_tenants.firm_a_id)

        # Phase 6 security headers check on API response
        h_resp = p_cli.get("/api/v1/meta/currencies", headers=p_hdrs)
        assert h_resp.status_code == 200
        assert h_resp.headers.get("x-content-type-options") == "nosniff"
        assert h_resp.headers.get("x-frame-options") == "DENY"
        assert h_resp.headers.get("permissions-policy") == "geolocation=(), camera=(), microphone=()"
        assert "default-src 'none'" in (h_resp.headers.get("content-security-policy") or "")

        # Create two clients (allowed c1, restricted c2)
        c1 = uuid.UUID(p_cli.post("/api/v1/clients", headers=p_hdrs, json={"client_code": f"AB1-{uuid.uuid4().hex[:4]}", "legal_name": "Allowed ABAC", "functional_currency": "INR"}).json()["data"]["id"])
        c2 = uuid.UUID(p_cli.post("/api/v1/clients", headers=p_hdrs, json={"client_code": f"AB2-{uuid.uuid4().hex[:4]}", "legal_name": "Blocked ABAC", "functional_currency": "INR"}).json()["data"]["id"])
        per2 = p_cli.post("/api/v1/periods", headers=p_hdrs, json={"client_id": str(c2), "period_code": "2026-12", "period_name": "Dec 26", "start_date": "2026-12-01", "end_date": "2026-12-31"}).json()["data"]["id"]

        # Grant senior access ONLY to c1
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.add(ClientAccessGrant(firm_id=seeded_tenants.firm_a_id, membership_id=senior_mem, client_id=c1, access_level="investigate", granted_by_membership_id=seeded_tenants.admin_membership_a_id))

        # DEF-004: Direct GET & unfiltered list on legacy Phase 4 routes enforce ClientAccessGrant ABAC
        assert s_cli.get(f"/api/v1/clients/{c1}", headers=s_hdrs).status_code == 200
        assert s_cli.get(f"/api/v1/clients/{c2}", headers=s_hdrs).status_code == 403
        assert s_cli.get(f"/api/v1/periods/{per2}", headers=s_hdrs).status_code == 403

        listed_clients = {r["id"] for r in s_cli.get("/api/v1/clients", headers=s_hdrs).json()["data"]}
        assert str(c1) in listed_clients
        assert str(c2) not in listed_clients

        listed_periods = {r["id"] for r in s_cli.get("/api/v1/periods", headers=s_hdrs).json()["data"]}
        assert per2 not in listed_periods

        # Unauthenticated fail-closed check
        with TestClient(app) as anon:
            assert anon.get("/api/v1/clients").status_code == 401
            assert anon.get("/api/v1/journals").status_code == 401
