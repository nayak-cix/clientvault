"""Phase 4 tests for Domain E (Exception Management) and Domain F (Reconciliation Foundation)."""

from __future__ import annotations

import base64
import uuid
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import AppSettings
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


def test_exception_workflow_rbac_concurrency_and_activity_history(
    app_engine, app_session_factory, seeded_tenants
):
    app = _make_app(app_engine)
    partner_email = f"p4-exc-partner-{uuid.uuid4().hex[:6]}@firm-a.test"
    senior_email = f"p4-exc-senior-{uuid.uuid4().hex[:6]}@firm-a.test"
    preparer_email = f"p4-exc-prep-{uuid.uuid4().hex[:6]}@firm-a.test"
    auditor_email = f"p4-exc-aud-{uuid.uuid4().hex[:6]}@firm-a.test"
    firm_b_email = f"p4-exc-b-{uuid.uuid4().hex[:6]}@firm-b.test"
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
    _, prep_membership_id = _create_verified_user(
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
        role_id=ROLE_PARTNER,
    )

    with (
        TestClient(app) as partner_cli,
        TestClient(app) as senior_cli,
        TestClient(app) as prep_cli,
        TestClient(app) as aud_cli,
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
        aud_hdrs = _login(
            aud_cli, email=auditor_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )
        _login(firm_b_cli, email=firm_b_email, password=pw, firm_id=seeded_tenants.firm_b_id)

        # Auditor lacks exceptions:investigate -> 403
        exc_ref = f"EXC-{uuid.uuid4().hex[:8]}"
        exc_payload = {
            "client_id": str(seeded_tenants.client_a_id),
            "period_id": str(seeded_tenants.period_a_id),
            "transaction_id": str(seeded_tenants.tx_a_id),
            "exception_ref": exc_ref,
            "title": "Unmatched clearing deposit",
            "flagged_reason": "Bank statement settlement missing GL journal entry",
            "required_action": "Obtain wire advice and book clearing journal",
            "classification": "system_anomaly",
            "severity": "high",
            "materiality": "material",
            "impact_amount": "2500.5000",
            "currency": "USD",
        }
        assert (
            aud_cli.post(
                "/api/v1/exceptions", headers=aud_hdrs, json=exc_payload
            ).status_code
            == 403
        )

        # Preparer creates exception idempotently
        idem_key = f"exc-idem-{uuid.uuid4().hex}"
        created = prep_cli.post(
            "/api/v1/exceptions",
            headers={**prep_hdrs, "Idempotency-Key": idem_key},
            json=exc_payload,
        )
        assert created.status_code == 201, created.text
        exc_data = created.json()["data"]
        exc_id = exc_data["id"]
        v = exc_data["version"]

        # Filtering works cleanly
        filtered = aud_cli.get(
            "/api/v1/exceptions",
            params={"severity": "high", "status": "open"},
        )
        assert filtered.status_code == 200
        assert any(row["id"] == exc_id for row in filtered.json()["data"])

        # Cross-firm access denied
        assert firm_b_cli.get(f"/api/v1/exceptions/{exc_id}").status_code == 404

        # Preparer cannot assign ownership (requires exceptions:assign) -> 403
        assert (
            prep_cli.post(
                f"/api/v1/exceptions/{exc_id}/assign",
                headers=prep_hdrs,
                json={"assignee_membership_id": str(prep_membership_id), "version": v},
            ).status_code
            == 403
        )

        # Senior assigns to preparer -> version increments
        assigned = senior_cli.post(
            f"/api/v1/exceptions/{exc_id}/assign",
            headers=senior_hdrs,
            json={
                "assignee_membership_id": str(prep_membership_id),
                "reason": "Assigning preparer for source wire collection",
                "version": v,
            },
        )
        assert assigned.status_code == 200, assigned.text
        v = assigned.json()["data"]["version"]

        # Preparer adds note & updates permitted metadata
        note_resp = prep_cli.post(
            f"/api/v1/exceptions/{exc_id}/notes",
            headers=prep_hdrs,
            json={"body": "Uploaded wire confirmation slip #W-882"},
        )
        assert note_resp.status_code == 201

        upd = prep_cli.patch(
            f"/api/v1/exceptions/{exc_id}",
            headers=prep_hdrs,
            json={"classification": "confirmed_error", "version": v},
        )
        assert upd.status_code == 200
        v = upd.json()["data"]["version"]

        # Invalid transition: open -> resolved directly fails (403 for preparer or 409 for partner)
        assert (
            partner_cli.post(
                f"/api/v1/exceptions/{exc_id}/transition",
                headers=partner_hdrs,
                json={
                    "target_status": "resolved",
                    "resolution_notes": "Skipping review",
                    "version": v,
                },
            ).status_code
            == 409
        )

        # Preparer cannot mark 'reviewed' (requires exceptions:review) -> 403
        assert (
            prep_cli.post(
                f"/api/v1/exceptions/{exc_id}/transition",
                headers=prep_hdrs,
                json={"target_status": "reviewed", "version": v},
            ).status_code
            == 403
        )

        # Senior moves open -> reviewed
        rev = senior_cli.post(
            f"/api/v1/exceptions/{exc_id}/transition",
            headers=senior_hdrs,
            json={"target_status": "reviewed", "version": v},
        )
        assert rev.status_code == 200
        v = rev.json()["data"]["version"]

        # Senior lacks exceptions:approve -> cannot approve
        assert (
            senior_cli.post(
                f"/api/v1/exceptions/{exc_id}/transition",
                headers=senior_hdrs,
                json={"target_status": "approved", "version": v},
            ).status_code
            == 403
        )

        # Partner moves reviewed -> approved
        appv = partner_cli.post(
            f"/api/v1/exceptions/{exc_id}/transition",
            headers=partner_hdrs,
            json={"target_status": "approved", "version": v},
        )
        assert appv.status_code == 200
        v = appv.json()["data"]["version"]

        # Concurrent resolution attempt with identical version -> [200, 409]
        def _race_resolve() -> int:
            with TestClient(app) as cli:
                hdrs = _login(
                    cli, email=partner_email, password=pw, firm_id=seeded_tenants.firm_a_id
                )
                res = cli.post(
                    f"/api/v1/exceptions/{exc_id}/transition",
                    headers=hdrs,
                    json={
                        "target_status": "resolved",
                        "resolution_notes": "Matched to clearing journal JV-441",
                        "version": v,
                    },
                )
                return res.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            r1 = pool.submit(_race_resolve)
            r2 = pool.submit(_race_resolve)
            resolve_statuses = sorted([r1.result(), r2.result()])
        assert resolve_statuses == [200, 409]

        # Complete exception activity history includes assignment, note, and audit events
        activity = aud_cli.get(f"/api/v1/exceptions/{exc_id}/activity")
        assert activity.status_code == 200
        types = {item["activity_type"] for item in activity.json()["data"]["items"]}
        assert {"assignment", "note", "audit"}.issubset(types)


def test_reconciliation_runs_matches_concurrency_and_cross_firm_denial(
    app_engine, app_session_factory, seeded_tenants
):
    app = _make_app(app_engine)
    partner_email = f"p4-rec-partner-{uuid.uuid4().hex[:6]}@firm-a.test"
    senior_email = f"p4-rec-senior-{uuid.uuid4().hex[:6]}@firm-a.test"
    preparer_email = f"p4-rec-prep-{uuid.uuid4().hex[:6]}@firm-a.test"
    firm_b_email = f"p4-rec-b-{uuid.uuid4().hex[:6]}@firm-b.test"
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
        role_id=ROLE_SENIOR,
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

        # Create clean client + period + accounts + draft -> posted transaction for reconciliation match
        c_resp = partner_cli.post(
            "/api/v1/clients",
            headers=partner_hdrs,
            json={
                "client_code": f"REC-{uuid.uuid4().hex[:6]}",
                "legal_name": "Recon Foundation Inc",
                "functional_currency": "USD",
            },
        )
        assert c_resp.status_code == 201
        client_id = c_resp.json()["data"]["id"]

        p_resp = senior_cli.post(
            "/api/v1/periods",
            headers=senior_hdrs,
            json={
                "client_id": client_id,
                "period_code": "2026-06",
                "period_name": "Jun 2026",
                "start_date": "2026-06-01",
                "end_date": "2026-06-30",
            },
        )
        assert p_resp.status_code == 201
        period_id = p_resp.json()["data"]["id"]

        coa_resp = senior_cli.post(
            "/api/v1/accounts/chart-of-accounts",
            headers=senior_hdrs,
            json={
                "client_id": client_id,
                "account_code": "1020",
                "account_name": "Treasury Bank",
                "account_type": "asset",
                "normal_balance": "debit",
                "currency": "USD",
            },
        )
        assert coa_resp.status_code == 201
        coa_id = coa_resp.json()["data"]["id"]

        fa_resp = senior_cli.post(
            "/api/v1/accounts/financial-accounts",
            headers=senior_hdrs,
            json={
                "client_id": client_id,
                "gl_account_id": coa_id,
                "account_name": "Main Treasury",
                "account_kind": "bank",
                "currency": "USD",
            },
        )
        assert fa_resp.status_code == 201
        fa_id = fa_resp.json()["data"]["id"]

        tx_resp = senior_cli.post(
            "/api/v1/transactions",
            headers=senior_hdrs,
            json={
                "client_id": client_id,
                "period_id": period_id,
                "financial_account_id": fa_id,
                "source_system": "bank_statement",
                "external_transaction_ref": f"REC-TX-{uuid.uuid4().hex[:6]}",
                "idempotency_key": f"rec-tx-idem-{uuid.uuid4().hex}",
                "transaction_date": "2026-06-15",
                "direction": "debit",
                "amount": "500.00",
                "currency": "USD",
                "description": "Treasury receipt",
            },
        )
        assert tx_resp.status_code == 201
        tx_id = tx_resp.json()["data"]["id"]

        # Partner posts tx so matched status transitions posted -> reconciled
        posted = partner_cli.post(
            f"/api/v1/transactions/{tx_id}/post",
            headers=partner_hdrs,
            json={"gl_account_id": coa_id},
        )
        assert posted.status_code == 200

        # Preparer lacks reconciliation:run -> 403
        run_payload = {
            "client_id": client_id,
            "period_id": period_id,
            "financial_account_id": fa_id,
            "idempotency_key": f"rec-run-{uuid.uuid4().hex}",
            "currency": "USD",
            "total_source_amount": "500.00",
            "total_ledger_amount": "500.00",
        }
        assert (
            prep_cli.post(
                "/api/v1/reconciliations/runs", headers=prep_hdrs, json=run_payload
            ).status_code
            == 403
        )

        # Idempotent creation + replay (validates Decimal formatting normalization too)
        run_created = senior_cli.post(
            "/api/v1/reconciliations/runs", headers=senior_hdrs, json=run_payload
        )
        assert run_created.status_code == 201, run_created.text
        run_id = run_created.json()["data"]["id"]
        v = run_created.json()["data"]["version"]

        run_replay = senior_cli.post(
            "/api/v1/reconciliations/runs", headers=senior_hdrs, json=run_payload
        )
        assert run_replay.status_code == 200
        assert run_replay.json()["data"]["id"] == run_id
        assert run_replay.json()["meta"]["idempotent_replay"] is True

        # Conflict on reused idempotency_key with changed amounts
        assert (
            senior_cli.post(
                "/api/v1/reconciliations/runs",
                headers=senior_hdrs,
                json={**run_payload, "total_source_amount": "600.00"},
            ).status_code
            == 409
        )

        # Cross-firm denial via RLS
        assert firm_b_cli.get(f"/api/v1/reconciliations/runs/{run_id}").status_code == 404

        # Transition queued -> running concurrently -> [200, 409]
        def _race_running() -> int:
            with TestClient(app) as cli:
                hdrs = _login(
                    cli, email=senior_email, password=pw, firm_id=seeded_tenants.firm_a_id
                )
                res = cli.post(
                    f"/api/v1/reconciliations/runs/{run_id}/status",
                    headers=hdrs,
                    json={"run_status": "running", "version": v},
                )
                return res.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            s1 = pool.submit(_race_running)
            s2 = pool.submit(_race_running)
            run_statuses = sorted([s1.result(), s2.result()])
        assert run_statuses == [200, 409]

        refetched = senior_cli.get(f"/api/v1/reconciliations/runs/{run_id}")
        assert refetched.status_code == 200
        v_running = refetched.json()["data"]["version"]

        # Register recorded match while run is running -> transitions posted tx -> reconciled
        match_resp = senior_cli.post(
            f"/api/v1/reconciliations/runs/{run_id}/matches",
            headers=senior_hdrs,
            json={
                "source_transaction_id": tx_id,
                "match_status": "matched",
                "matched_amount": "500.0000",
                "variance_amount": "0.0000",
                "currency": "USD",
                "matching_rationale": "Exact amount and reference match recorded by reviewer",
            },
        )
        assert match_resp.status_code == 201, match_resp.text

        tx_after = senior_cli.get(f"/api/v1/transactions/{tx_id}")
        assert tx_after.status_code == 200
        assert tx_after.json()["data"]["status"] == "reconciled"

        # Complete run; invalid transition after completed fails 409
        completed = senior_cli.post(
            f"/api/v1/reconciliations/runs/{run_id}/status",
            headers=senior_hdrs,
            json={"run_status": "completed", "version": v_running},
        )
        assert completed.status_code == 200
        v_done = completed.json()["data"]["version"]
        assert (
            senior_cli.post(
                f"/api/v1/reconciliations/runs/{run_id}/status",
                headers=senior_hdrs,
                json={"run_status": "running", "version": v_done},
            ).status_code
            == 409
        )
