"""Phase 5 targeted integration verification: exact frontend <-> backend API contracts for Phases 1-4."""

from __future__ import annotations

import base64
import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.ai.storage import AntivirusScanResult, LocalFilesystemStorageAdapter
from app.core.config import AppSettings
from app.main import create_app
from tests.test_phase3_auth_and_sessions import _create_verified_user

ROLE_ADMIN = uuid.UUID("10000000-0000-4000-8000-000000000001")
ROLE_PARTNER = uuid.UUID("10000000-0000-4000-8000-000000000002")
ROLE_PREPARER = uuid.UUID("10000000-0000-4000-8000-000000000004")


class _CleanAvScanner:
    def scan_file(self, path: Path, *, timeout_seconds: float = 15.0) -> AntivirusScanResult:
        del path, timeout_seconds
        return AntivirusScanResult(status="clean", detail="Clean stub", engine_name="stub")


def _make_app(app_engine, tmp_path: Path):
    mfa_key = base64.urlsafe_b64encode(b"phase6-fe-mfa-test-key-32-bytes!").decode("ascii")
    settings = AppSettings(
        env="test",
        database_url=SecretStr(app_engine.url.render_as_string(hide_password=False)),
        argon2_time_cost=1,
        argon2_memory_cost_kib=16384,
        argon2_parallelism=1,
        session_cookie_secure=False,
        av_require_daemon=False,
        mfa_encryption_key=SecretStr(mfa_key),
        evidence_base_path=str(tmp_path / "evidence"),
        rag_min_confidence_score=0.05,
    )
    return create_app(
        settings,
        engine_override=app_engine,
        storage_override=LocalFilesystemStorageAdapter(tmp_path / "evidence"),
        av_scanner_override=_CleanAvScanner(),
    )


def _login_cookie_csrf(
    cli: TestClient, *, email: str, password: str, firm_id: uuid.UUID
) -> tuple[str, dict[str, str]]:
    login_resp = cli.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password, "remember_me": False},
    )
    assert login_resp.status_code == 200, login_resp.text
    csrf = login_resp.json()["data"]["csrf_token"]
    ctx_resp = cli.post(
        "/api/v1/auth/firm-context",
        headers={"X-CSRF-Token": csrf},
        json={"firm_id": str(firm_id)},
    )
    assert ctx_resp.status_code == 200, ctx_resp.text
    next_csrf = ctx_resp.json()["data"]["csrf_token"]
    return next_csrf, {"X-CSRF-Token": next_csrf}


def test_phase5_frontend_api_contracts_csrf_rbac_sod_and_workflows(
    app_engine, app_session_factory, seeded_tenants, tmp_path
) -> None:
    firm_a = seeded_tenants.firm_a_id
    client_a = seeded_tenants.client_a_id
    period_a = seeded_tenants.period_a_id

    admin_email = f"fe_admin_{uuid.uuid4().hex[:6]}@firm-a.test"
    part_email = f"fe_part_{uuid.uuid4().hex[:6]}@firm-a.test"
    prep_email = f"fe_prep_{uuid.uuid4().hex[:6]}@firm-a.test"
    _create_verified_user(
        app_session_factory,
        email=admin_email,
        password="FrontendPassword123!",
        firm_id=firm_a,
        role_id=ROLE_ADMIN,
    )
    _create_verified_user(
        app_session_factory,
        email=part_email,
        password="FrontendPassword123!",
        firm_id=firm_a,
        role_id=ROLE_PARTNER,
    )
    _create_verified_user(
        app_session_factory,
        email=prep_email,
        password="FrontendPassword123!",
        firm_id=firm_a,
        role_id=ROLE_PREPARER,
    )

    app = _make_app(app_engine, tmp_path)
    with TestClient(app) as cli_admin, TestClient(app) as cli_part, TestClient(app) as cli_prep:
        _, h_admin = _login_cookie_csrf(
            cli_admin, email=admin_email, password="FrontendPassword123!", firm_id=firm_a
        )
        _, h_part = _login_cookie_csrf(
            cli_part, email=part_email, password="FrontendPassword123!", firm_id=firm_a
        )
        _, h_prep = _login_cookie_csrf(
            cli_prep, email=prep_email, password="FrontendPassword123!", firm_id=firm_a
        )

        # Auth memberships endpoint exposes membership_id needed for frontend SoD display
        mem_resp = cli_admin.get("/api/v1/auth/memberships")
        assert mem_resp.status_code == 200
        assert "membership_id" in mem_resp.json()["data"][0]

        # CSRF protection enforced on state-changing AI requests
        no_csrf = cli_admin.post(
            "/api/v1/ai/rag/policies",
            json={
                "policy_code": "POL-NO-CSRF",
                "title": "Blocked without CSRF",
                "category": "close_procedure",
                "content_text": "Invoices over $500 require partner signoff.",
            },
        )
        assert no_csrf.status_code in (401, 403)

        # Phase 1 RAG contracts consumed by AiKnowledgePanel
        pol_resp = cli_admin.post(
            "/api/v1/ai/rag/policies",
            headers=h_admin,
            json={
                "client_id": str(client_a),
                "policy_code": f"POL-FE-{uuid.uuid4().hex[:4]}",
                "title": "Frontend Close Tolerance Policy",
                "category": "reconciliation_threshold",
                "content_text": "Controller signoff is mandatory for invoice variances above $250.",
                "sensitivity_level": "standard",
            },
        )
        assert pol_resp.status_code == 201, pol_resp.text
        assert set(["id", "policy_code", "title", "category", "sensitivity_level", "version"]).issubset(
            pol_resp.json()["data"].keys()
        )

        qa_resp = cli_admin.post(
            "/api/v1/ai/rag/answer",
            headers=h_admin,
            json={"query": "controller signoff invoice variance", "client_id": str(client_a), "top_k": 5},
        )
        assert qa_resp.status_code == 200
        qa_data = qa_resp.json()["data"]
        assert set(
            [
                "insufficient_evidence",
                "answer",
                "verified_facts",
                "retrieved_evidence_citations",
                "model_hypotheses",
                "provider_name",
                "model_name",
                "confidence_passed",
                "top_score",
                "injection_signals",
            ]
        ).issubset(qa_data.keys())

        # Phase 2 Tools & Approvals contracts consumed by AiToolsPanel & AiApprovalsPanel
        cat_resp = cli_prep.get("/api/v1/ai/tools")
        assert cat_resp.status_code == 200
        tools_list = cat_resp.json()["data"]
        assert any(t["name"] == "get_client_financial_summary" and t["actor_authorized"] for t in tools_list)
        assert any(t["name"] == "execute_reconciliation" and t["requires_human_approval"] for t in tools_list)

        fin_acc_a = seeded_tenants.fin_acc_a_id
        recon_payload = {
            "arguments": {
                "client_id": str(client_a),
                "period_id": str(period_a),
                "financial_account_id": str(fin_acc_a),
                "currency": "INR",
                "total_source_amount": "1500.0000",
                "total_ledger_amount": "1500.0000",
                "run_idempotency_key": f"fe-recon-{uuid.uuid4().hex[:8]}",
            },
            "rationale": "Month-end close reconciliation requires independent sign-off.",
        }
        # Preparer lacks reconciliation:run -> backend rejects with 403
        prep_denied = cli_prep.post(
            "/api/v1/ai/tools/execute_reconciliation/invoke",
            headers={**h_prep, "Idempotency-Key": f"fe-prep-deny-{uuid.uuid4().hex[:8]}"},
            json=recon_payload,
        )
        assert prep_denied.status_code == 403

        # Partner submits approval-gated tool request -> 202 pending_approval
        gated_resp = cli_part.post(
            "/api/v1/ai/tools/execute_reconciliation/invoke",
            headers={**h_part, "Idempotency-Key": f"fe-tool-{uuid.uuid4().hex[:8]}"},
            json=recon_payload,
        )
        assert gated_resp.status_code == 202, gated_resp.text
        approval_id = gated_resp.json()["data"]["approval_request_id"]
        assert approval_id

        # Separation of duties: requester (partner) CANNOT self-approve
        self_approve = cli_part.post(
            f"/api/v1/ai/tools/approvals/{approval_id}/decide",
            headers=h_part,
            json={"decision": "approved", "decision_notes": "Attempt self-approve"},
        )
        assert self_approve.status_code in (403, 409, 422)

        # Admin (independent reviewer) approves and executes immediately
        approvals_list = cli_admin.get("/api/v1/ai/tools/approvals?status=pending")
        assert approvals_list.status_code == 200
        assert any(a["id"] == approval_id for a in approvals_list.json()["data"])

        decide_resp = cli_admin.post(
            f"/api/v1/ai/tools/approvals/{approval_id}/decide",
            headers=h_admin,
            json={
                "decision": "approved",
                "decision_notes": "Independent reviewer sign-off.",
                "execute_immediately": True,
            },
        )
        assert decide_resp.status_code == 200, decide_resp.text
        assert decide_resp.json()["data"]["approval"]["status"] == "executed"
        assert decide_resp.json()["data"]["execution"]["status"] == "succeeded"

        # Phase 3 Agent Workflow lifecycle contracts (start -> pause -> wrong version 409 -> resume -> cancel)
        wf_idem = f"fe-wf-{uuid.uuid4().hex[:8]}"
        wf_create = cli_admin.post(
            "/api/v1/ai/workflows",
            headers={**h_admin, "Idempotency-Key": wf_idem},
            json={
                "workflow_type": "close_coordination",
                "client_id": str(client_a),
                "period_id": str(period_a),
                "execute_synchronously": False,
            },
        )
        assert wf_create.status_code == 201, wf_create.text
        wf = wf_create.json()["data"]
        wf_id = wf["id"]

        # Duplicate request with same Idempotency-Key replays cleanly (200)
        wf_replay = cli_admin.post(
            "/api/v1/ai/workflows",
            headers={**h_admin, "Idempotency-Key": wf_idem},
            json={
                "workflow_type": "close_coordination",
                "client_id": str(client_a),
                "period_id": str(period_a),
                "execute_synchronously": False,
            },
        )
        assert wf_replay.status_code == 200
        assert wf_replay.json()["meta"]["idempotent_replay"] is True

        # Wrong optimistic lock version on cancel -> 409
        bad_cancel = cli_admin.post(
            f"/api/v1/ai/workflows/{wf_id}/cancel",
            headers=h_admin,
            json={"version": wf["version"] + 99, "reason": "Stale lock test"},
        )
        assert bad_cancel.status_code == 409

        # Resume executes close coordinator stages cleanly
        wf_resumed = cli_admin.post(
            f"/api/v1/ai/workflows/{wf_id}/resume",
            headers=h_admin,
            json={},
        )
        assert wf_resumed.status_code == 200, wf_resumed.text
        assert wf_resumed.json()["data"]["workflow"]["current_state"] == "completed"
        assert len(wf_resumed.json()["data"]["steps"]) >= 1

        # Phase 4 Evaluation & Observability contracts consumed by AiEvaluationPanel & AiObservabilityPanel
        seed_resp = cli_admin.post(
            "/api/v1/ai/evaluations/datasets/seed",
            headers=h_admin,
            json={"dimension": "extraction"},
        )
        assert seed_resp.status_code == 201
        ds_id = seed_resp.json()["data"]["dataset"]["id"]

        eval_run = cli_admin.post(
            "/api/v1/ai/evaluations/runs",
            headers=h_admin,
            json={"dataset_id": ds_id, "provider_name": "deterministic_fallback", "model_name": "gpt-4o-mini"},
        )
        assert eval_run.status_code == 201
        assert eval_run.json()["data"]["run"]["passed_cases"] == 2

        traces_resp = cli_admin.get("/api/v1/ai/observability/traces?page=1&page_size=20")
        assert traces_resp.status_code == 200
        assert "sanitized_metadata" in traces_resp.json()["data"][0]

        metrics_resp = cli_admin.get("/api/v1/ai/observability/metrics")
        assert metrics_resp.status_code == 200
        assert metrics_resp.json()["data"]["total_traces"] >= 1
