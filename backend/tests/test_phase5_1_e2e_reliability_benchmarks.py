"""Phase 5.1 E2E workflow (real DB + ClamAV + Poppler/OCR + Ollama), failure recovery, security, & benchmarks."""

from __future__ import annotations

import base64
import logging
import os
import shutil
import socket
import subprocess
import time
import tracemalloc
import uuid
import zlib
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from redis.exceptions import RedisError
from sqlalchemy import text

from app.ai.storage import LocalFilesystemStorageAdapter
from app.core.config import AppSettings
from app.core.exceptions import ServiceUnavailableError
from app.db.session import tenant_session
from app.integrations.redis_client import RedisManager
from app.main import create_app
from app.security.rate_limit import HybridRateLimiter
from app.workers.jobs import BackgroundJobDispatcher
from app.workers.retry import RetryPolicy
from tests.test_phase3_auth_and_sessions import _create_verified_user

ROLE_PARTNER = uuid.UUID("10000000-0000-4000-8000-000000000002")
ROLE_PREPARER = uuid.UUID("10000000-0000-4000-8000-000000000004")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _build_standards_pdf(lines: list[str]) -> bytes:
    content_ops = "BT /F1 12 Tf 50 220 Td\n" + "\n".join(
        f"({ln.replace('(', '').replace(')', '')}) Tj 0 -16 Td" for ln in lines
    ) + "\nET"
    compressed = zlib.compress(content_ops.encode("latin-1"))
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /Resources << /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >> /MediaBox [0 0 600 280] /Contents 4 0 R >> endobj\n",
        (
            f"4 0 obj << /Length {len(compressed)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
            + compressed
            + b"\nendstream endobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii"))
    return bytes(out)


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


def test_full_end_to_end_live_pipeline_with_clamav_ollama_and_benchmarks(
    app_engine, app_session_factory, seeded_tenants, tmp_path: Path, caplog
):
    """End-to-end Phase 5 acceptance WITHOUT mocks on DB, storage, live clamscan, or live Ollama gemma3:1b."""
    if not shutil.which("clamscan") or not Path("/var/lib/clamav").exists():
        pytest.skip("ClamAV CLI + CVD database unavailable")
    models_dir = Path("/usr/share/ollama/.ollama/models")
    if not shutil.which("ollama") or not (models_dir / "manifests/registry.ollama.ai/library/gemma3/1b").exists():
        pytest.skip("Ollama or gemma3:1b unavailable")

    caplog.set_level(logging.INFO)
    port = _free_port()
    env = os.environ.copy()
    env["HOME"] = str(tmp_path / "ollama_e2e")
    env["OLLAMA_MODELS"] = str(models_dir)
    env["OLLAMA_HOST"] = f"127.0.0.1:{port}"
    Path(env["HOME"]).mkdir(parents=True, exist_ok=True)

    ollama_proc = subprocess.Popen(
        ["ollama", "serve"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        for _ in range(60):
            try:
                if httpx.get(f"http://127.0.0.1:{port}/api/tags", timeout=1.0).status_code == 200:
                    break
            except Exception:
                time.sleep(0.25)

        mfa_key = base64.urlsafe_b64encode(b"phase51-e2e-mfa-key-32-bytes-00").decode("ascii")
        settings = AppSettings(
            env="test",
            database_url=SecretStr(app_engine.url.render_as_string(hide_password=False)),
            argon2_time_cost=1,
            argon2_memory_cost_kib=16384,
            argon2_parallelism=1,
            session_cookie_secure=False,
            mfa_encryption_key=SecretStr(mfa_key),
            evidence_base_path=str(tmp_path / "e2e_evidence"),
            av_scan_enabled=True,
            av_timeout_seconds=90.0,
            ai_provider="ollama",
            ollama_base_url=f"http://127.0.0.1:{port}",
            ai_extraction_model="gemma3:1b",
            ai_analysis_model="gemma3:1b",
            ai_request_timeout_seconds=120.0,
        )
        # NO overrides: real LocalFilesystemStorageAdapter + real HybridClamAVScanner (/usr/bin/clamscan)
        # + real CompositeOcrProvider + real OllamaModelProvider (gemma3:1b) + real PostgreSQL 15.18
        app = create_app(settings, engine_override=app_engine)

        prep_email = f"p51-prep-{uuid.uuid4().hex[:6]}@firm-a.test"
        partner_email = f"p51-part-{uuid.uuid4().hex[:6]}@firm-a.test"
        pw = "StrongPhase51E2E!123"

        _create_verified_user(
            app_session_factory,
            email=prep_email,
            password=pw,
            firm_id=seeded_tenants.firm_a_id,
            role_id=ROLE_PREPARER,
        )
        _create_verified_user(
            app_session_factory,
            email=partner_email,
            password=pw,
            firm_id=seeded_tenants.firm_a_id,
            role_id=ROLE_PARTNER,
        )

        inv_num = f"INV-E2E-{uuid.uuid4().hex[:6]}"
        pdf_bytes = _build_standards_pdf(
            [
                f"Invoice Number: {inv_num}",
                "Invoice Date: 2026-06-01",
                "Due Date: 2026-07-01",
                "Supplier: Harborfront Audit Supplies",
                "Currency: USD",
                "ITEM: Assurance Toolkit | qty=1 | unit_price=800.00 | amount=800.00",
                "Subtotal: 800.00",
                "Tax: 80.00",
                "Total: 880.00",
            ]
        )

        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
            tx_count_before = ts.execute(text("SELECT count(*) FROM transactions")).scalar_one()

        tracemalloc.start()
        with TestClient(app) as prep_cli, TestClient(app) as partner_cli:
            prep_hdrs = _login(
                prep_cli, email=prep_email, password=pw, firm_id=seeded_tenants.firm_a_id
            )
            partner_hdrs = _login(
                partner_cli, email=partner_email, password=pw, firm_id=seeded_tenants.firm_a_id
            )

            # Live provider health
            p_stat = prep_cli.get("/api/v1/ai/providers/status")
            assert p_stat.status_code == 200
            assert p_stat.json()["data"]["model_available"] is True
            assert "gemma3:1b" in p_stat.json()["data"]["available_models"]

            # Step 2-5: Real binary upload + real cold ClamAV scan + encrypted opaque key storage
            t_up_0 = time.perf_counter()
            up = prep_cli.post(
                "/api/v1/documents/upload",
                params={
                    "client_id": str(seeded_tenants.client_a_id),
                    "period_id": str(seeded_tenants.period_a_id),
                    "document_category": "purchase_invoice",
                },
                headers={
                    **prep_hdrs,
                    "X-Filename": "e2e-live-invoice.pdf",
                    "Content-Type": "application/pdf",
                    "X-Correlation-ID": "p51-e2e-corr-01",
                },
                content=pdf_bytes,
            )
            upload_latency_s = time.perf_counter() - t_up_0
            assert up.status_code == 201, up.text
            assert up.headers.get("X-Correlation-ID") == "p51-e2e-corr-01"
            doc_id = up.json()["data"]["id"]
            assert up.json()["data"]["scan_status"] == "clean"

            # Steps 6-14: Real OCR + live Ollama gemma3:1b hybrid extraction + validation + provenance
            t_proc_0 = time.perf_counter()
            proc = prep_cli.post(
                f"/api/v1/ai/documents/{doc_id}/process",
                headers=prep_hdrs,
                json={"execute_synchronously": True},
            )
            proc_latency_s = time.perf_counter() - t_proc_0
            assert proc.status_code == 202, proc.text
            run_id = proc.json()["data"]["extraction_run_id"]
            assert run_id is not None

            run_data = prep_cli.get(f"/api/v1/ai/extractions/{run_id}").json()["data"]
            assert run_data["status"] == "needs_review"
            assert run_data["validation_passed"] is True
            assert run_data["provider_name"] == "ollama"
            assert run_data["effective_payload"]["total"] == "880.0000"

            # Steps 15-18: Human correction + compare + SoD rejection + Partner approval
            corr = prep_cli.post(
                f"/api/v1/ai/extractions/{run_id}/corrections",
                headers=prep_hdrs,
                json={
                    "version": run_data["version"],
                    "corrections": [
                        {
                            "field_path": "tax_identifier",
                            "corrected_value": "US-TIN-44-8812",
                            "correction_reason": "Verified vendor tax ID from W-9",
                        }
                    ],
                },
            )
            assert corr.status_code == 200
            v2 = corr.json()["data"]["effective_payload"] and prep_cli.get(
                f"/api/v1/ai/extractions/{run_id}"
            ).json()["data"]["version"]

            # Self/preparer cannot approve
            assert (
                prep_cli.post(
                    f"/api/v1/ai/extractions/{run_id}/review",
                    headers=prep_hdrs,
                    json={"decision": "approved", "version": v2},
                ).status_code
                == 403
            )

            appv = partner_cli.post(
                f"/api/v1/ai/extractions/{run_id}/review",
                headers=partner_hdrs,
                json={"decision": "approved", "version": v2, "review_notes": "E2E approved"},
            )
            assert appv.status_code == 200
            assert appv.json()["data"]["status"] == "approved"

            # Corrupted PDF rejected cleanly
            bad_pdf = prep_cli.post(
                "/api/v1/documents/upload",
                params={"client_id": str(seeded_tenants.client_a_id)},
                headers={**prep_hdrs, "X-Filename": "corrupt.pdf", "Content-Type": "application/pdf"},
                content=b"\x00\xffcorrupt-not-pdf",
            )
            assert bad_pdf.status_code == 422

        _current, peak_mem_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        # Steps 19-20: Verify audit events & zero unauthorized financial postings, zero secret leaks in logs
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
            tx_count_after = ts.execute(text("SELECT count(*) FROM transactions")).scalar_one()
            assert tx_count_after == tx_count_before

            audit_actions = set(
                ts.execute(
                    text("SELECT action FROM audit_events WHERE firm_id = :fid"),
                    {"fid": str(seeded_tenants.firm_a_id)},
                ).scalars()
            )
            assert {
                "document.ingested",
                "document.extraction_completed",
                "extraction.fields_corrected",
                "extraction.review.approved",
            }.issubset(audit_actions)

        log_dump = caplog.text
        assert "StrongPhase51E2E!123" not in log_dump
        assert "phase51-e2e-mfa-key" not in log_dump
        print(
            f"\nBENCHMARK_E2E: upload_plus_cold_clamscan={upload_latency_s:.2f}s "
            f"ocr_plus_gemma3_1b={proc_latency_s:.2f}s peak_mem_mb={peak_mem_bytes / (1024*1024):.2f}"
        )
    finally:
        ollama_proc.terminate()
        try:
            ollama_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            ollama_proc.kill()


def test_failure_recovery_redis_outage_dead_letter_and_pool_recovery(
    app_engine, app_session_factory, seeded_tenants
):
    """Verify Redis outage isolation, PG job dead-letter exhaustion, and SQLAlchemy pool recovery."""
    # 1. Redis disconnected when optional vs required
    opt_redis = RedisManager(redis_url="redis://127.0.0.1:6399/0", required=False, socket_timeout_seconds=0.2, connect_timeout_seconds=0.2)
    h_opt = opt_redis.check_health()
    assert h_opt.required is False
    assert h_opt.status in ("unhealthy", "degraded")

    req_redis = RedisManager(redis_url="redis://127.0.0.1:6399/0", required=True, socket_timeout_seconds=0.2, connect_timeout_seconds=0.2)
    req_health = req_redis.check_health()
    assert req_health.required is True
    assert req_health.status == "unhealthy"
    assert req_redis.client is not None
    with pytest.raises(RedisError):
        req_redis.client.ping()

    # In production with rate_limit_require_redis_in_prod=True and broken Redis, rate limiter fails closed
    prod_rl = HybridRateLimiter(redis_manager=opt_redis, env="production", require_redis_in_prod=True)
    with pytest.raises(ServiceUnavailableError):
        prod_rl.check_and_consume(bucket="k1", limit=5, window_seconds=60)

    # 2. PostgreSQL BackgroundJob dead-letter transition after max_attempts exhaustion & zero partial rows
    dispatcher = BackgroundJobDispatcher(
        app_session_factory,
        retry_policy=RetryPolicy(max_attempts=2, base_backoff_seconds=0.1, max_backoff_seconds=1.0),
    )
    job, created = dispatcher.enqueue(
        firm_id=seeded_tenants.firm_a_id,
        job_type="document.ai_extract",
        idempotency_key=f"p51-dlq-{uuid.uuid4().hex}",
        payload_metadata={"document_id": str(uuid.uuid4())},
        max_attempts=2,
    )
    assert created is True

    class _AlwaysFailHandler:
        job_type = "document.ai_extract"

        def handle(self, j, session):
            raise RuntimeError("Simulated crash before commit")

    res1 = dispatcher.execute(firm_id=seeded_tenants.firm_a_id, job_id=job.id, handler=_AlwaysFailHandler())
    assert res1.status == "failed"
    assert res1.next_retry_delay_seconds == 0.1

    res2 = dispatcher.execute(firm_id=seeded_tenants.firm_a_id, job_id=job.id, handler=_AlwaysFailHandler())
    assert res2.status == "dead_letter"
    assert res2.attempt_count == 2

    # Subsequent execution replay on dead_letter does not re-run handler
    res3 = dispatcher.execute(firm_id=seeded_tenants.firm_a_id, job_id=job.id, handler=_AlwaysFailHandler())
    assert res3.status == "dead_letter"
    assert res3.attempt_count == 2

    # 3. DB connection interruption recovery (dispose pool cleanly + verify fresh query succeeds)
    app_engine.dispose()
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
        cnt = ts.execute(text("SELECT count(*) FROM clients")).scalar_one()
        assert cnt >= 1
