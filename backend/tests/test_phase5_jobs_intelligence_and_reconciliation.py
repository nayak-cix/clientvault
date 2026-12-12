"""Phase 5 tests: Async background job retries/savepoints, exception intelligence, reconciliation assistance, and provider status."""

from __future__ import annotations

import base64
import uuid
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select, text

from app.ai.models_adapter import (
    ModelHealthStatus,
    ModelInvocationResult,
    OllamaModelProvider,
)
from app.ai.ocr import OcrNormalizedDocument
from app.ai.storage import AntivirusScanResult, LocalFilesystemStorageAdapter
from app.core.config import AppSettings
from app.db.models.accounting import ChartOfAccount, FinancialAccount, LedgerEntry, Transaction
from app.db.session import tenant_session
from app.main import create_app
from tests.test_phase3_auth_and_sessions import _create_verified_user

ROLE_PARTNER = uuid.UUID("10000000-0000-4000-8000-000000000002")
ROLE_SENIOR = uuid.UUID("10000000-0000-4000-8000-000000000003")
ROLE_PREPARER = uuid.UUID("10000000-0000-4000-8000-000000000004")


class _CleanAvScanner:
    def scan_file(self, path: Path, *, timeout_seconds: float = 15.0) -> AntivirusScanResult:
        return AntivirusScanResult(status="clean", detail="Clean", engine_name="stub")


class _FlakyOnceOcrProvider:
    """Simulates a worker interruption/failure on attempt 1 and succeeds cleanly on retry."""

    provider_name = "flaky_once_ocr"
    provider_version = "1.0.0"

    def __init__(self, inner) -> None:
        self._inner = inner
        self.calls = 0

    def extract_document(self, **kwargs) -> OcrNormalizedDocument:
        self.calls += 1
        if self.calls == 1:
            raise TimeoutError("Simulated transient OCR timeout")
        return self._inner.extract_document(**kwargs)


class _StubAdvisoryModelProvider:
    provider_name = "stub_advisory_llm"

    def health_check(self) -> ModelHealthStatus:
        return ModelHealthStatus(
            provider_name=self.provider_name,
            configured=True,
            available=True,
            mode="local",
            model_names=("qwen2.5:7b-instruct",),
            detail="Stubbed local model available",
        )

    def generate_structured_json(self, *, task: str, model_name: str, **kwargs) -> ModelInvocationResult:
        return ModelInvocationResult(
            provider_name=self.provider_name,
            model_name=model_name,
            model_version="qwen2.5:7b-instruct",
            parsed_json={
                "hypotheses": [
                    {
                        "summary": "Possible missing bank wire receipt matching settlement date",
                        "confidence": "medium",
                    }
                ]
            },
            latency_ms=12,
        )


def _make_app(app_engine, tmp_path: Path, *, ocr_provider=None, model_provider=None):
    mfa_key = base64.urlsafe_b64encode(b"phase5-mfa-test-key-32-bytes-000").decode("ascii")
    settings = AppSettings(
        env="test",
        database_url=SecretStr(app_engine.url.render_as_string(hide_password=False)),
        argon2_time_cost=1,
        argon2_memory_cost_kib=16384,
        argon2_parallelism=1,
        session_cookie_secure=False,
        mfa_encryption_key=SecretStr(mfa_key),
        evidence_base_path=str(tmp_path / "evidence"),
    )
    return create_app(
        settings,
        engine_override=app_engine,
        storage_override=LocalFilesystemStorageAdapter(tmp_path / "evidence"),
        av_scanner_override=_CleanAvScanner(),
        ocr_provider_override=ocr_provider,
        model_provider_override=model_provider,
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


def test_async_job_idempotency_retry_savepoint_and_failure_recovery(
    app_engine, app_session_factory, seeded_tenants, tmp_path
):
    from app.ai.ocr import DeterministicPdfAndTextOcrProvider

    flaky_ocr = _FlakyOnceOcrProvider(DeterministicPdfAndTextOcrProvider())
    app = _make_app(app_engine, tmp_path, ocr_provider=flaky_ocr)
    prep_email = f"p5-job-prep-{uuid.uuid4().hex[:6]}@firm-a.test"
    pw = "StrongPhase5Pass!123"
    _create_verified_user(
        app_session_factory,
        email=prep_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PREPARER,
    )

    with TestClient(app) as cli:
        hdrs = _login(cli, email=prep_email, password=pw, firm_id=seeded_tenants.firm_a_id)
        up = cli.post(
            "/api/v1/documents/upload",
            params={
                "client_id": str(seeded_tenants.client_a_id),
                "document_category": "receipt",
            },
            headers={**hdrs, "X-Filename": "retry-rec.txt", "Content-Type": "text/plain"},
            content=f"Merchant: Retry Cafe\nCurrency: USD\nSubtotal: 20.00\nTax: 2.00\nTotal: 22.00\nRef: {uuid.uuid4()}".encode(),
        )
        assert up.status_code == 201
        doc_id = up.json()["data"]["id"]

        # Queue without executing -> queued
        q1 = cli.post(
            f"/api/v1/ai/documents/{doc_id}/process",
            headers=hdrs,
            json={"execute_synchronously": False},
        )
        assert q1.status_code == 202
        job_id = q1.json()["data"]["job"]["id"]
        assert q1.json()["data"]["job"]["status"] == "queued"
        assert q1.json()["data"]["idempotent_replay"] is False

        # Duplicate enqueue returns exact same job idempotently
        q2 = cli.post(
            f"/api/v1/ai/documents/{doc_id}/process",
            headers=hdrs,
            json={"execute_synchronously": False},
        )
        assert q2.status_code == 202
        assert q2.json()["data"]["job"]["id"] == job_id
        assert q2.json()["data"]["idempotent_replay"] is True

        # Attempt 1 fails -> 'failed', attempt_count=1, zero partial OCR rows
        exec1 = cli.post(f"/api/v1/ai/jobs/{job_id}/execute", headers=hdrs)
        assert exec1.status_code == 200
        assert exec1.json()["data"]["status"] == "failed"
        assert exec1.json()["data"]["attempt_count"] == 1
        assert cli.get(f"/api/v1/ai/documents/{doc_id}/ocr").status_code == 404

        # Retry succeeds -> 'succeeded', attempt_count=2, OCR & extraction populated
        exec2 = cli.post(f"/api/v1/ai/jobs/{job_id}/execute", headers=hdrs)
        assert exec2.status_code == 200
        assert exec2.json()["data"]["status"] == "succeeded"
        assert exec2.json()["data"]["attempt_count"] == 2
        assert cli.get(f"/api/v1/ai/documents/{doc_id}/ocr").status_code == 200


def test_exception_intelligence_reconciliation_assist_and_provider_status(
    app_engine, app_session_factory, seeded_tenants, tmp_path
):
    app = _make_app(app_engine, tmp_path, model_provider=_StubAdvisoryModelProvider())
    partner_email = f"p5-intel-part-{uuid.uuid4().hex[:6]}@firm-a.test"
    senior_email = f"p5-intel-sen-{uuid.uuid4().hex[:6]}@firm-a.test"
    prep_email = f"p5-intel-prep-{uuid.uuid4().hex[:6]}@firm-a.test"
    pw = "StrongPhase5Pass!123"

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
        email=prep_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_PREPARER,
    )

    # Record initial status of seeded exception & tx so we prove strictly advisory behavior
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
        orig_exc_status = ts.execute(
            text("SELECT status FROM exceptions WHERE id = :eid"),
            {"eid": str(seeded_tenants.exc_a_id)},
        ).scalar_one()

        # Create clean period + COA + financial account + candidate tx + matching ledger entry
        client_id = seeded_tenants.client_a_id
        period = ts.execute(
            select(FinancialAccount).where(
                FinancialAccount.firm_id == seeded_tenants.firm_a_id,
                FinancialAccount.id == seeded_tenants.fin_acc_a_id,
            )
        ).scalar_one()
        gl = ts.execute(
            select(ChartOfAccount).where(
                ChartOfAccount.firm_id == seeded_tenants.firm_a_id,
                ChartOfAccount.client_id == client_id,
            )
        ).scalars().first()
        assert period is not None and gl is not None

        cand_tx = Transaction(
            firm_id=seeded_tenants.firm_a_id,
            client_id=client_id,
            period_id=seeded_tenants.period_a_id,
            financial_account_id=seeded_tenants.fin_acc_a_id,
            source_system="bank_statement",
            external_transaction_ref="WIRE-MATCH-9001",
            idempotency_key=f"p5-cand-{uuid.uuid4().hex}",
            transaction_date=seeded_tenants.period_start_date
            if hasattr(seeded_tenants, "period_start_date")
            else ts.execute(
                text("SELECT start_date FROM accounting_periods WHERE id = :pid"),
                {"pid": str(seeded_tenants.period_a_id)},
            ).scalar_one(),
            direction="debit",
            amount=Decimal("777.0000"),
            currency="USD",
            description="Acme consulting settlement wire",
            status="posted",
            raw_payload_hash="c" * 64,
        )
        ts.add(cand_tx)
        ts.flush()

        le = LedgerEntry(
            firm_id=seeded_tenants.firm_a_id,
            client_id=client_id,
            period_id=seeded_tenants.period_a_id,
            gl_account_id=gl.id,
            transaction_id=cand_tx.id,
            journal_batch_ref="JV-WIRE-MATCH-9001",
            entry_date=cand_tx.transaction_date,
            debit_amount=Decimal("777.0000"),
            credit_amount=Decimal("0.0000"),
            currency="USD",
            status="posted",
        )
        ts.add(le)
        ts.flush()
        cand_tx_id = cand_tx.id
        le_id = le.id

    with TestClient(app) as senior_cli, TestClient(app) as prep_cli:
        senior_hdrs = _login(
            senior_cli, email=senior_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )
        prep_hdrs = _login(
            prep_cli, email=prep_email, password=pw, firm_id=seeded_tenants.firm_a_id
        )

        # Provider status health endpoint
        prov_status = senior_cli.get("/api/v1/ai/providers/status")
        assert prov_status.status_code == 200
        assert prov_status.json()["data"]["ocr_provider"] == "deterministic_local_ocr"
        assert prov_status.json()["data"]["model_available"] is True

        # Exception intelligence creates advisory AiAnalysisResult + InvestigationRecord without altering exception status
        intel = prep_cli.post(
            "/api/v1/ai/exception-intelligence",
            headers=prep_hdrs,
            json={
                "client_id": str(seeded_tenants.client_a_id),
                "period_id": str(seeded_tenants.period_a_id),
                "exception_id": str(seeded_tenants.exc_a_id),
            },
        )
        assert intel.status_code == 201, intel.text
        intel_data = intel.json()["data"]
        assert intel_data["advisory_only"] is True
        assert intel_data["untrusted_input_isolated"] is True
        assert any(
            f["category"] == "missing_supporting_document"
            for f in intel_data["deterministic_findings"]
        )
        assert len(intel_data["ai_hypotheses"]) == 1

        # Acknowledge advisory analysis
        ack = senior_cli.post(
            f"/api/v1/ai/analyses/{intel_data['id']}/review",
            headers=senior_hdrs,
            json={"review_status": "acknowledged"},
        )
        assert ack.status_code == 200
        assert ack.json()["data"]["review_status"] == "acknowledged"

        # Reconciliation suggestions generate scored match without mutating transaction status
        rec_assist = senior_cli.post(
            "/api/v1/ai/reconciliation-suggestions",
            headers=senior_hdrs,
            json={
                "client_id": str(seeded_tenants.client_a_id),
                "period_id": str(seeded_tenants.period_a_id),
                "max_date_lag_days": 5,
            },
        )
        assert rec_assist.status_code == 201, rec_assist.text
        rec_data = rec_assist.json()["data"]
        assert rec_data["advisory_only"] is True
        matches = rec_data["candidate_matches"]
        assert any(
            m["source_transaction_id"] == str(cand_tx_id)
            and m["ledger_entry_id"] == str(le_id)
            and m["match_kind"] == "deterministic_exact"
            for m in matches
        )

    # Confirm non-mutation guarantees in DB + real unreachable Ollama check
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
        after_exc_status = ts.execute(
            text("SELECT status FROM exceptions WHERE id = :eid"),
            {"eid": str(seeded_tenants.exc_a_id)},
        ).scalar_one()
        assert after_exc_status == orig_exc_status

        after_tx_status = ts.execute(
            text("SELECT status FROM transactions WHERE id = :tid"),
            {"tid": str(cand_tx_id)},
        ).scalar_one()
        assert after_tx_status == "posted"  # Never auto-reconciled

    # Real local Ollama health check accurately reports unavailable when daemon isn't running
    ollama_real = OllamaModelProvider(base_url="http://127.0.0.1:11434")
    real_health = ollama_real.health_check(timeout_seconds=0.5)
    assert real_health.provider_name == "ollama"
    assert real_health.configured is True
    assert real_health.available is False
