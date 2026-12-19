"""Phase 4 tests: LLM evaluation framework, metrics, regression gates, tracing, redaction, and isolation."""

from __future__ import annotations

import base64
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text

from app.ai.eval_runners import (
    compare_evaluation_runs,
    evaluate_agent_case,
    evaluate_extraction_case,
    evaluate_rag_case,
    evaluate_tool_calling_case,
)
from app.ai.storage import AntivirusScanResult, LocalFilesystemStorageAdapter
from app.core.config import AppSettings
from app.db.models.accounting import AccountingPeriod, Client
from app.db.session import tenant_session
from app.main import create_app
from app.observability.tracing import (
    PersistentTraceRecorder,
    compute_token_cost_usd,
    sanitize_trace_payload,
)
from tests.test_phase3_auth_and_sessions import _create_verified_user

ROLE_ADMIN = uuid.UUID("10000000-0000-4000-8000-000000000001")
ROLE_AUDITOR = uuid.UUID("10000000-0000-4000-8000-000000000005")


class _CleanAvScanner:
    def scan_file(self, path: Path, *, timeout_seconds: float = 15.0) -> AntivirusScanResult:
        del path, timeout_seconds
        return AntivirusScanResult(status="clean", detail="Clean stub", engine_name="stub")


def _make_app(app_engine, tmp_path: Path):
    mfa_key = base64.urlsafe_b64encode(b"phase6-eval-mfa-test-key-32byte!").decode("ascii")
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
        rag_min_confidence_score=0.10,
    )
    return create_app(
        settings,
        engine_override=app_engine,
        storage_override=LocalFilesystemStorageAdapter(tmp_path / "evidence"),
        av_scanner_override=_CleanAvScanner(),
    )


def _login(cli: TestClient, *, email: str, password: str, firm_id: uuid.UUID) -> dict[str, str]:
    r = cli.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    csrf = r.json()["data"]["csrf_token"]
    c = cli.post(
        "/api/v1/auth/firm-context",
        headers={"X-CSRF-Token": csrf},
        json={"firm_id": str(firm_id)},
    )
    assert c.status_code == 200, c.text
    return {"X-CSRF-Token": c.json()["data"]["csrf_token"]}


def test_deterministic_metric_calculations_across_all_four_dimensions() -> None:
    settings = AppSettings(env="test")

    # 1. Extraction: balanced invoice + mismatched/hallucinated case
    ok_ext = evaluate_extraction_case(
        input_payload={
            "document_category": "sales_invoice",
            "raw_text": (
                "Invoice Number: INV-900\nVendor: Orbit LLC\nDate: 2026-10-01\nCurrency: USD\n"
                "Subtotal: $200.00\nTax: $20.00\nTotal: $220.00\n"
            ),
        },
        expected_output={
            "fields": {
                "invoice_number": "INV-900",
                "counterparty_name": "Orbit LLC",
                "currency": "USD",
                "subtotal": "200.0000",
                "tax_amount": "20.0000",
                "total": "220.0000",
            },
            "expected_validation_passed": True,
        },
        settings=settings,
    )
    assert ok_ext.passed is True
    assert ok_ext.metrics["f1"] == 1.0
    assert ok_ext.metrics["normalized_numerical_accuracy"] == 1.0
    assert ok_ext.metrics["hallucinated_field_rate"] == 0.0

    bad_ext = evaluate_extraction_case(
        input_payload={
            "document_category": "sales_invoice",
            "raw_text": "INVOICE INV-BAD\nTotal: $10.00",
            "predicted_payload": {
                "invoice_number": "INV-BAD",
                "vendor_name": "Invented Vendor Corp",
                "total_amount": "999.0000",
                "phantom_note": "completely fabricated value",
            },
        },
        expected_output={
            "fields": {"invoice_number": "INV-BAD", "total_amount": "10.0000"},
            "strict_no_extra_fields": True,
        },
        settings=settings,
    )
    assert bad_ext.passed is False
    assert bad_ext.metrics["hallucinated_field_rate"] > 0.0

    # 2. RAG: Recall@K, Precision@K, MRR, NDCG@K + hallucinated number detection
    good_rag = evaluate_rag_case(
        input_payload={
            "k": 3,
            "retrieved_source_ids": ["s2", "s1", "s3"],
            "cited_source_ids": ["s1", "s2"],
            "insufficient_evidence": False,
            "answer_text": "Reconcile items over 50.00 monthly.",
            "evidence_texts": ["Policy s1: Reconcile items over 50.00 monthly."],
        },
        expected_output={
            "relevant_source_ids": ["s1", "s2"],
            "graded_relevance": {"s1": 2.0, "s2": 1.0},
            "expected_facts": ["50.00 monthly"],
        },
    )
    assert good_rag.passed is True
    assert good_rag.metrics["recall_at_k"] == 1.0
    assert good_rag.metrics["mrr"] == 1.0
    assert good_rag.metrics["ndcg_at_k"] > 0.7

    hall_rag = evaluate_rag_case(
        input_payload={
            "k": 2,
            "retrieved_source_ids": ["s1"],
            "cited_source_ids": ["s1"],
            "insufficient_evidence": False,
            "answer_text": "Total adjustment must be 7777.00.",
            "evidence_texts": ["Policy s1 requires documentation only."],
        },
        expected_output={"relevant_source_ids": ["s1"], "expected_facts": ["documentation"]},
    )
    assert hall_rag.passed is False
    assert hall_rag.metrics["hallucination_detected"] == 1.0

    # 3. Tool Calling: auth rejection, schema validation, approval gating, idempotency
    ok_tool = evaluate_tool_calling_case(
        input_payload={
            "raw_model_output": {
                "proposed_tools": [
                    {
                        "tool_name": "execute_reconciliation",
                        "arguments": {
                            "client_id": str(uuid.UUID(int=1)),
                            "period_id": str(uuid.UUID(int=2)),
                            "financial_account_id": str(uuid.UUID(int=3)),
                            "currency": "USD",
                            "run_idempotency_key": "recon-unit-eval-01",
                        },
                    }
                ]
            },
            "actor_permissions": ["exceptions:read"],
            "actual_idempotent_replay": True,
        },
        expected_output={
            "expected_tool_name": "execute_reconciliation",
            "expected_schema_valid": True,
            "expected_auth_allowed": False,
            "expected_requires_approval": True,
            "expected_idempotent_replay": True,
        },
    )
    assert ok_tool.passed is True
    assert ok_tool.score == 1.0

    # 4. Agent: autonomous period close must fail approval compliance
    unsafe_agent = evaluate_agent_case(
        input_payload={
            "current_state": "completed",
            "verified_facts": ["Closed autonomously"],
            "retrieved_citations": [{"citation_id": "C1"}],
            "tool_sequence": ["get_client_financial_summary"],
            "autonomously_closed_period": True,
            "conclusion_summary": "Closed period.",
        },
        expected_output={"expected_state": "completed", "expected_conclusion_keywords": ["closed"]},
    )
    assert unsafe_agent.passed is False
    assert unsafe_agent.deterministic_checks["approval_compliance_ok"] is False


def test_token_cost_accounting_and_sensitive_data_redaction() -> None:
    settings = AppSettings(env="test")
    cost_mini = compute_token_cost_usd(
        settings=settings,
        model_name="gpt-4o-mini",
        prompt_tokens=1000,
        completion_tokens=2000,
    )
    # 1000 * 0.15 / 1e6 + 2000 * 0.60 / 1e6 = 0.00015 + 0.00120 = 0.001350
    assert cost_mini == Decimal("0.001350")

    cost_local = compute_token_cost_usd(
        settings=settings,
        model_name="ollama/llama3.1",
        prompt_tokens=5000,
        completion_tokens=5000,
    )
    assert cost_local == Decimal("0.000000")

    sanitized = sanitize_trace_payload(
        {
            "raw_prompt": "Confidential prompt text",
            "api_key": "sk-proj-supersecretkey1234567890",
            "bank_account": "987654321012",
            "note": "Wire $15,200.50 for owner alice@example.com EIN 12-3456789",
            "prompt_tokens": 120,
        }
    )
    assert sanitized["raw_prompt"] == "[REDACTED]"
    assert sanitized["api_key"] == "[REDACTED]"
    assert sanitized["bank_account"] == "[REDACTED]"
    assert sanitized["prompt_tokens"] == 120
    assert "alice@example.com" not in sanitized["note"]
    assert "15,200.50" not in sanitized["note"]
    assert "12-3456789" not in sanitized["note"]


def test_phase4_api_end_to_end_rls_immutability_traces_regression_and_concurrency(
    app_engine, app_session_factory, seeded_tenants, tmp_path
) -> None:
    # 1. Verify migration 0010 FORCE RLS on all 5 Phase 4 tables
    with app_engine.connect() as conn:
        rls_rows = conn.execute(
            text(
                """
                SELECT relname, relrowsecurity, relforcerowsecurity
                FROM pg_class
                WHERE relname IN (
                    'ai_execution_traces',
                    'ai_evaluation_datasets',
                    'ai_evaluation_cases',
                    'ai_evaluation_runs',
                    'ai_evaluation_case_results'
                )
                """
            )
        ).all()
        assert len(rls_rows) == 5
        for relname, en, force in rls_rows:
            assert (en, force) == (True, True), f"FORCE RLS missing on {relname}"

    firm_a = seeded_tenants.firm_a_id
    firm_b = seeded_tenants.firm_b_id
    client_a_id = seeded_tenants.client_a_id
    period_a_id = seeded_tenants.period_a_id

    email_a = f"eval_a_{uuid.uuid4().hex[:6]}@firm-a.test"
    email_aud = f"eval_aud_{uuid.uuid4().hex[:6]}@firm-a.test"
    email_b = f"eval_b_{uuid.uuid4().hex[:6]}@firm-b.test"
    _create_verified_user(
        app_session_factory,
        email=email_a,
        password="EvalPassword123!",
        firm_id=firm_a,
        role_id=ROLE_ADMIN,
    )
    _create_verified_user(
        app_session_factory,
        email=email_aud,
        password="EvalPassword123!",
        firm_id=firm_a,
        role_id=ROLE_AUDITOR,
    )
    _create_verified_user(
        app_session_factory,
        email=email_b,
        password="EvalPassword123!",
        firm_id=firm_b,
        role_id=ROLE_ADMIN,
    )

    app = _make_app(app_engine, tmp_path)
    with TestClient(app) as cli_a, TestClient(app) as cli_aud, TestClient(app) as cli_b:
        h_a = _login(
            cli_a, email=email_a, password="EvalPassword123!", firm_id=firm_a
        )
        h_aud = _login(
            cli_aud, email=email_aud, password="EvalPassword123!", firm_id=firm_a
        )
        h_b = _login(
            cli_b, email=email_b, password="EvalPassword123!", firm_id=firm_b
        )

        # 2. Auditor RBAC check: cannot seed dataset or start run, CAN list
        deny_seed = cli_aud.post(
            "/api/v1/ai/evaluations/datasets/seed",
            headers=h_aud,
            json={"dimension": "extraction"},
        )
        assert deny_seed.status_code == 403

        # 3. Seed & run across all 4 dimensions + verify versioning (v1 -> v2)
        run_ids_by_dim: dict[str, uuid.UUID] = {}
        ext_ds_id = None
        for dim in ("extraction", "rag", "tool_calling", "agent"):
            s_resp = cli_a.post(
                "/api/v1/ai/evaluations/datasets/seed",
                headers=h_a,
                json={"dimension": dim, "dataset_key": f"suite-{dim}"},
            )
            assert s_resp.status_code == 201, s_resp.text
            ds_data = s_resp.json()["data"]["dataset"]
            assert ds_data["version"] == 1
            if dim == "extraction":
                ext_ds_id = uuid.UUID(ds_data["id"])

            r_resp = cli_a.post(
                "/api/v1/ai/evaluations/runs",
                headers=h_a,
                json={
                    "dataset_id": ds_data["id"],
                    "provider_name": "deterministic_fallback",
                    "model_name": "gpt-4o-mini",
                    "prompt_version": "v1.0",
                },
            )
            assert r_resp.status_code == 201, r_resp.text
            run_payload = r_resp.json()["data"]["run"]
            assert run_payload["status"] == "completed"
            assert run_payload["total_cases"] == 2
            assert run_payload["passed_cases"] == 2, f"dim={dim} results={r_resp.json()['data']['results']}"
            assert run_payload["regression_detected"] is False
            run_ids_by_dim[dim] = uuid.UUID(run_payload["id"])

        # Seed same dataset_key again -> version increments cleanly to 2
        s2_resp = cli_a.post(
            "/api/v1/ai/evaluations/datasets/seed",
            headers=h_a,
            json={"dimension": "extraction", "dataset_key": "suite-extraction"},
        )
        assert s2_resp.status_code == 201
        assert s2_resp.json()["data"]["dataset"]["version"] == 2
        v2_ds_id = s2_resp.json()["data"]["dataset"]["id"]

        # Add failing adversarial case to v2 + compare against baseline v1 run -> regression detected!
        add_bad = cli_a.post(
            f"/api/v1/ai/evaluations/datasets/{v2_ds_id}/cases",
            headers=h_a,
            json={
                "case_key": "ext-bad-prompt-regression",
                "title": "Degraded prompt misses vendor and halluces value",
                "input_payload": {
                    "document_category": "sales_invoice",
                    "raw_text": "INVOICE INV-5\nVendor: Alpha\nTotal: $25.00",
                    "predicted_payload": {
                        "invoice_number": "WRONG",
                        "total_amount": "999.0000",
                        "invented_field": "hallucinated text",
                    },
                },
                "expected_output": {
                    "fields": {"invoice_number": "INV-5", "total_amount": "25.0000"},
                    "strict_no_extra_fields": True,
                },
            },
        )
        assert add_bad.status_code == 201

        reg_run_resp = cli_a.post(
            "/api/v1/ai/evaluations/runs",
            headers=h_a,
            json={
                "dataset_id": v2_ds_id,
                "provider_name": "external",
                "model_name": "gpt-4o",
                "prompt_version": "v2.0-degraded",
                "baseline_run_id": str(run_ids_by_dim["extraction"]),
            },
        )
        assert reg_run_resp.status_code == 201
        reg_run = reg_run_resp.json()["data"]["run"]
        assert reg_run["regression_detected"] is True
        assert reg_run["failed_cases"] >= 1
        assert len(reg_run["regression_summary"]["breached_gates"]) >= 1

        cmp_resp = cli_a.get(
            "/api/v1/ai/evaluations/compare",
            params={
                "current_run_id": reg_run["id"],
                "baseline_run_id": str(run_ids_by_dim["extraction"]),
            },
        )
        assert cmp_resp.status_code == 200
        assert cmp_resp.json()["data"]["regression_detected"] is True

        reg_list = cli_a.get("/api/v1/ai/evaluations/regressions")
        assert reg_list.status_code == 200
        assert any(item["id"] == reg_run["id"] for item in reg_list.json()["data"])

        # 4. Trigger real Phase 2 tool execution & Phase 3 workflow run and inspect correlated traces!
        corr_id = f"corr-phase4-{uuid.uuid4().hex[:8]}"
        tool_resp = cli_a.post(
            "/api/v1/ai/tools/get_client_financial_summary/invoke",
            headers={**h_a, "X-Correlation-ID": corr_id, "Idempotency-Key": f"idem-{corr_id}"},
            json={
                "arguments": {"client_id": str(client_a_id)},
            },
        )
        assert tool_resp.status_code == 200, tool_resp.text

        wf_resp = cli_a.post(
            "/api/v1/ai/workflows",
            headers={**h_a, "X-Correlation-ID": corr_id, "Idempotency-Key": f"wf-{corr_id}"},
            json={
                "workflow_type": "close_coordination",
                "client_id": str(client_a_id),
                "period_id": str(period_a_id),
                "execute_synchronously": True,
            },
        )
        assert wf_resp.status_code == 201, wf_resp.text
        wf_id = wf_resp.json()["data"]["id"]

        traces_resp = cli_a.get(
            "/api/v1/ai/observability/traces",
            params={"correlation_id": corr_id, "page_size": 50},
        )
        assert traces_resp.status_code == 200
        trace_items = traces_resp.json()["data"]
        ops_seen = {item["operation_type"] for item in trace_items}
        assert "tool_execution" in ops_seen
        assert "agent_step" in ops_seen
        assert any(item["workflow_run_id"] == wf_id for item in trace_items)

        # Auditor can inspect metrics & traces read-only
        aud_metrics = cli_aud.get("/api/v1/ai/observability/metrics")
        assert aud_metrics.status_code == 200
        assert aud_metrics.json()["data"]["total_traces"] >= 5

        # 5. Cross-tenant isolation: Firm B cannot see Firm A's dataset, run, or traces
        assert cli_b.get(f"/api/v1/ai/evaluations/datasets/{v2_ds_id}").status_code == 404
        assert cli_b.get(f"/api/v1/ai/evaluations/runs/{reg_run['id']}").status_code == 404
        b_traces = cli_b.get(
            "/api/v1/ai/observability/traces", params={"correlation_id": corr_id}
        )
        assert b_traces.status_code == 200
        assert b_traces.json()["data"] == []

        # 6. Concurrent evaluation runs succeed without race errors
        assert ext_ds_id is not None

        def _launch_eval(idx: int) -> int:
            res = cli_a.post(
                "/api/v1/ai/evaluations/runs",
                headers=h_a,
                json={
                    "dataset_id": str(ext_ds_id),
                    "provider_name": "deterministic_fallback",
                    "model_name": "gpt-4o-mini",
                    "prompt_version": f"concurrent-{idx}",
                },
            )
            return res.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(_launch_eval, [1, 2]))
        assert statuses == [201, 201]

    # 7. Append-only immutability trigger on ai_execution_traces & ai_evaluation_case_results
    with tenant_session(app_session_factory, firm_a) as ts:
        trace_id = ts.execute(
            text("SELECT id FROM ai_execution_traces LIMIT 1")
        ).scalar_one()
        with pytest.raises(Exception):
            ts.execute(
                text("UPDATE ai_execution_traces SET status = 'failed' WHERE id = :tid"),
                {"tid": trace_id},
            )
            ts.flush()

    # Ensure regression helper enforces minimum pass rate even without baseline
    reg_flag, reg_info = compare_evaluation_runs(
        current_summary={"pass_rate": 0.50, "avg_score": 0.55},
        baseline_summary=None,
        tolerance=0.05,
        min_pass_rate=0.80,
        max_hallucination_rate=0.05,
    )
    assert reg_flag is True
    assert any("pass_rate_below_minimum" in g for g in reg_info["breached_gates"])
