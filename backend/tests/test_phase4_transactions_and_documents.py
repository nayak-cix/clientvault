"""Phase 4 tests for Domain C (Transactions & Accounts) and Domain D (Documents & Evidence)."""

from __future__ import annotations

import base64
import hashlib
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import AppSettings
from app.db.session import tenant_session
from app.main import create_app
from tests.test_phase3_auth_and_sessions import _create_verified_user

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


def test_transactions_precision_idempotency_immutability_and_concurrent_posting(
    app_engine, app_session_factory, seeded_tenants
):
    app = _make_app(app_engine)
    partner_email = f"p4-tx-partner-{uuid.uuid4().hex[:6]}@firm-a.test"
    senior_email = f"p4-tx-senior-{uuid.uuid4().hex[:6]}@firm-a.test"
    auditor_email = f"p4-tx-auditor-{uuid.uuid4().hex[:6]}@firm-a.test"
    firm_b_email = f"p4-tx-b-{uuid.uuid4().hex[:6]}@firm-b.test"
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
        email=auditor_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_AUDITOR,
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
        TestClient(app) as auditor_cli,
        TestClient(app) as firm_b_cli,
    ):
        partner_hdrs = _login(
            partner_cli, email=partner_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )
        senior_hdrs = _login(
            senior_cli, email=senior_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )
        auditor_hdrs = _login(
            auditor_cli, email=auditor_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )
        firm_b_hdrs = _login(
            firm_b_cli, email=firm_b_email, password=pw, firm_id=seeded_tenants.firm_b_id
        )

        client_resp = partner_cli.post(
            "/api/v1/clients",
            headers=partner_hdrs,
            json={
                "client_code": f"TXC-{uuid.uuid4().hex[:6]}",
                "legal_name": "Ledger Precision Ltd",
                "functional_currency": "USD",
            },
        )
        assert client_resp.status_code == 201
        client_id = client_resp.json()["data"]["id"]

        period_resp = senior_cli.post(
            "/api/v1/periods",
            headers=senior_hdrs,
            json={
                "client_id": client_id,
                "period_code": "2026-04",
                "period_name": "Apr 2026",
                "start_date": "2026-04-01",
                "end_date": "2026-04-30",
            },
        )
        assert period_resp.status_code == 201
        period_id = period_resp.json()["data"]["id"]

        coa_resp = senior_cli.post(
            "/api/v1/accounts/chart-of-accounts",
            headers=senior_hdrs,
            json={
                "client_id": client_id,
                "account_code": f"1010-{uuid.uuid4().hex[:4]}",
                "account_name": "Operating Bank GL",
                "account_type": "asset",
                "normal_balance": "debit",
                "currency": "USD",
            },
        )
        assert coa_resp.status_code == 201, coa_resp.text
        coa_id = coa_resp.json()["data"]["id"]

        fa_resp = senior_cli.post(
            "/api/v1/accounts/financial-accounts",
            headers=senior_hdrs,
            json={
                "client_id": client_id,
                "gl_account_id": coa_id,
                "account_name": "Primary Checking",
                "account_kind": "bank",
                "currency": "USD",
            },
        )
        assert fa_resp.status_code == 201, fa_resp.text
        fa_id = fa_resp.json()["data"]["id"]

        # Precision & currency validation
        bad_precision = senior_cli.post(
            "/api/v1/transactions",
            headers=senior_hdrs,
            json={
                "client_id": client_id,
                "period_id": period_id,
                "financial_account_id": fa_id,
                "source_system": "bank_statement",
                "external_transaction_ref": "EXT-BAD-1",
                "idempotency_key": "idem-bad-prec",
                "transaction_date": "2026-04-10",
                "direction": "debit",
                "amount": "10.12345",
                "currency": "USD",
                "description": "Excess fractional digits",
            },
        )
        assert bad_precision.status_code == 422

        bad_currency = senior_cli.post(
            "/api/v1/transactions",
            headers=senior_hdrs,
            json={
                "client_id": client_id,
                "period_id": period_id,
                "financial_account_id": fa_id,
                "source_system": "bank_statement",
                "external_transaction_ref": "EXT-BAD-2",
                "idempotency_key": "idem-bad-curr",
                "transaction_date": "2026-04-10",
                "direction": "debit",
                "amount": "100.0000",
                "currency": "usd",
                "description": "Invalid ISO currency case",
            },
        )
        assert bad_currency.status_code == 422

        # Out-of-period date rejected
        out_of_period = senior_cli.post(
            "/api/v1/transactions",
            headers=senior_hdrs,
            json={
                "client_id": client_id,
                "period_id": period_id,
                "financial_account_id": fa_id,
                "source_system": "bank_statement",
                "external_transaction_ref": "EXT-OOR",
                "idempotency_key": "idem-oor-1",
                "transaction_date": "2026-05-01",
                "direction": "debit",
                "amount": "100.0000",
                "currency": "USD",
                "description": "Out of period date",
            },
        )
        assert out_of_period.status_code == 422

        # Valid 4-decimal Decimal registration + idempotency
        idem_key = f"tx-idem-{uuid.uuid4().hex}"
        ext_ref = f"BANK-{uuid.uuid4().hex[:8]}"
        tx_payload = {
            "client_id": client_id,
            "period_id": period_id,
            "financial_account_id": fa_id,
            "source_system": "bank_statement",
            "external_transaction_ref": ext_ref,
            "idempotency_key": idem_key,
            "transaction_date": "2026-04-15",
            "direction": "debit",
            "amount": "12345.6789",
            "currency": "USD",
            "description": "Wire settlement",
            "counterparty_name": "Acme Vendor",
        }
        tx_created = senior_cli.post(
            "/api/v1/transactions", headers=senior_hdrs, json=tx_payload
        )
        assert tx_created.status_code == 201, tx_created.text
        tx_id = tx_created.json()["data"]["id"]
        assert tx_created.json()["data"]["amount"] == "12345.6789"
        assert tx_created.json()["data"]["status"] == "imported"

        # Deterministic replay returns 200 OK
        tx_replay = senior_cli.post(
            "/api/v1/transactions", headers=senior_hdrs, json=tx_payload
        )
        assert tx_replay.status_code == 200
        assert tx_replay.json()["data"]["id"] == tx_id
        assert tx_replay.json()["meta"]["idempotent_replay"] is True

        # Same idempotency key with conflicting amount returns 409
        tx_conflict = senior_cli.post(
            "/api/v1/transactions",
            headers=senior_hdrs,
            json={**tx_payload, "amount": "99999.0000"},
        )
        assert tx_conflict.status_code == 409

        # Different idempotency key with duplicate external_transaction_ref returns 409
        dup_ext = senior_cli.post(
            "/api/v1/transactions",
            headers=senior_hdrs,
            json={**tx_payload, "idempotency_key": f"tx-idem-other-{uuid.uuid4().hex}"},
        )
        assert dup_ext.status_code == 409

        # Auditor cannot ingest or post
        assert (
            auditor_cli.post(
                "/api/v1/transactions",
                headers=auditor_hdrs,
                json={
                    **tx_payload,
                    "external_transaction_ref": f"BANK-AUD-{uuid.uuid4().hex[:6]}",
                    "idempotency_key": f"tx-aud-{uuid.uuid4().hex}",
                },
            ).status_code
            == 403
        )

        # Draft transaction update succeeds while 'imported'
        draft_upd = senior_cli.patch(
            f"/api/v1/transactions/{tx_id}",
            headers=senior_hdrs,
            json={"description": "Wire settlement corrected", "amount": "12345.6700"},
        )
        assert draft_upd.status_code == 200
        assert draft_upd.json()["data"]["amount"] == "12345.6700"

        # Cross-firm tenant isolation: Firm B cannot view or register under Firm A IDs
        assert firm_b_cli.get(f"/api/v1/transactions/{tx_id}").status_code == 404
        assert (
            firm_b_cli.post(
                "/api/v1/transactions",
                headers=firm_b_hdrs,
                json={
                    **tx_payload,
                    "external_transaction_ref": "CROSS-FIRM-EXT",
                    "idempotency_key": "cross-firm-idem",
                },
            ).status_code
            == 409  # RLS hides Firm A client -> missing/archived conflict
        )

        # Senior accountant lacks adjustments:approve -> denied 403 on post
        assert (
            senior_cli.post(
                f"/api/v1/transactions/{tx_id}/post",
                headers=senior_hdrs,
                json={"gl_account_id": coa_id},
            ).status_code
            == 403
        )

        # Concurrent posting race by partner approvers: exactly one posts (200), second fails (409)
        def _race_post() -> int:
            with TestClient(app) as cli:
                hdrs = _login(
                    cli, email=partner_email, password=pw, firm_id=seeded_tenants.firm_a_id
                )
                res = cli.post(
                    f"/api/v1/transactions/{tx_id}/post",
                    headers=hdrs,
                    json={"gl_account_id": coa_id, "journal_batch_ref": "BATCH-2026-04"},
                )
                return res.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            p1 = pool.submit(_race_post)
            p2 = pool.submit(_race_post)
            post_statuses = sorted([p1.result(), p2.result()])
        assert post_statuses == [200, 409]

        # Posted transaction cannot be edited through API
        assert (
            partner_cli.patch(
                f"/api/v1/transactions/{tx_id}",
                headers=partner_hdrs,
                json={"description": "Tamper attempt"},
            ).status_code
            == 409
        )

        # Phase 1 PostgreSQL trigger immutability check remains intact on posted transaction
        with pytest.raises(DBAPIError):
            with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
                ts.execute(
                    text(
                        "UPDATE transactions SET amount = 1.0000 WHERE id = :tid"
                    ),
                    {"tid": tx_id},
                )


def test_document_registration_sanitization_security_and_evidence_links(
    app_engine, app_session_factory, seeded_tenants
):
    app = _make_app(app_engine)
    preparer_email = f"p4-doc-prep-{uuid.uuid4().hex[:6]}@firm-a.test"
    auditor_email = f"p4-doc-aud-{uuid.uuid4().hex[:6]}@firm-a.test"
    firm_b_email = f"p4-doc-b-{uuid.uuid4().hex[:6]}@firm-b.test"
    pw = "StrongPhase4Pass!123"

    _create_verified_user(
        app_session_factory,
        email=preparer_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PREPARER,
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
        email=firm_b_email,
        password=pw,
        firm_id=seeded_tenants.firm_b_id,
        role_id=ROLE_PREPARER,
    )

    digest = hashlib.sha256(b"invoice-pdf-evidence-bytes").hexdigest()

    with (
        TestClient(app) as prep_cli,
        TestClient(app) as aud_cli,
        TestClient(app) as firm_b_cli,
    ):
        prep_hdrs = _login(
            prep_cli, email=preparer_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )
        aud_hdrs = _login(
            aud_cli, email=auditor_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )
        firm_b_hdrs = _login(
            firm_b_cli, email=firm_b_email, password=pw, firm_id=seeded_tenants.firm_b_id
        )

        # Auditor lacks documents:upload -> denied 403
        assert (
            aud_cli.post(
                "/api/v1/documents",
                headers=aud_hdrs,
                json={
                    "client_id": str(seeded_tenants.client_a_id),
                    "period_id": str(seeded_tenants.period_a_id),
                    "original_filename": "auditor-denied.pdf",
                    "mime_type": "application/pdf",
                    "byte_size": 1024,
                    "sha256_digest": digest,
                },
            ).status_code
            == 403
        )

        # Path traversal filename, unsupported MIME type, and excessive byte size rejected
        for bad_payload in [
            {
                "client_id": str(seeded_tenants.client_a_id),
                "original_filename": "../etc/passwd.pdf",
                "mime_type": "application/pdf",
                "byte_size": 500,
                "sha256_digest": digest,
            },
            {
                "client_id": str(seeded_tenants.client_a_id),
                "original_filename": "malware.exe",
                "mime_type": "application/x-msdownload",
                "byte_size": 500,
                "sha256_digest": digest,
            },
            {
                "client_id": str(seeded_tenants.client_a_id),
                "original_filename": "huge.pdf",
                "mime_type": "application/pdf",
                "byte_size": 100_000_000,
                "sha256_digest": digest,
            },
        ]:
            assert (
                prep_cli.post(
                    "/api/v1/documents", headers=prep_hdrs, json=bad_payload
                ).status_code
                == 422
            )

        # Valid registration + idempotency + response secret/path stripping
        idem_key = f"doc-idem-{uuid.uuid4().hex}"
        doc_payload = {
            "client_id": str(seeded_tenants.client_a_id),
            "period_id": str(seeded_tenants.period_a_id),
            "original_filename": "april-bank-statement.pdf",
            "mime_type": "application/pdf",
            "byte_size": 20480,
            "sha256_digest": digest,
        }
        reg = prep_cli.post(
            "/api/v1/documents",
            headers={**prep_hdrs, "Idempotency-Key": idem_key},
            json=doc_payload,
        )
        assert reg.status_code == 201, reg.text
        doc_data = reg.json()["data"]
        doc_id = doc_data["id"]

        # Must not leak internal storage paths or KMS key identifiers
        assert "storage_key" not in doc_data
        assert "encryption_key_id" not in doc_data
        assert "storage_backend" not in doc_data

        replay = prep_cli.post(
            "/api/v1/documents",
            headers={**prep_hdrs, "Idempotency-Key": idem_key},
            json=doc_payload,
        )
        assert replay.status_code == 200
        assert replay.json()["data"]["id"] == doc_id

        # Auditor within Firm A can read sanitized document metadata
        assert aud_cli.get(f"/api/v1/documents/{doc_id}").status_code == 200

        # Cross-firm retrieval & linking denied via RLS
        assert firm_b_cli.get(f"/api/v1/documents/{doc_id}").status_code == 404
        assert (
            firm_b_cli.post(
                "/api/v1/documents/evidence-links",
                headers=firm_b_hdrs,
                json={
                    "document_id": doc_id,
                    "transaction_id": str(seeded_tenants.tx_a_id),
                    "notes": "Cross-tenant link attempt",
                },
            ).status_code
            == 404
        )

        # Attach evidence link to seeded Firm A transaction & exception
        link_resp = prep_cli.post(
            "/api/v1/documents/evidence-links",
            headers=prep_hdrs,
            json={
                "document_id": doc_id,
                "transaction_id": str(seeded_tenants.tx_a_id),
                "exception_id": str(seeded_tenants.exc_a_id),
                "notes": "Supporting bank statement page 2",
            },
        )
        assert link_resp.status_code == 201, link_resp.text
        assert link_resp.json()["data"]["document_id"] == doc_id
        assert link_resp.json()["data"]["transaction_id"] == str(seeded_tenants.tx_a_id)
