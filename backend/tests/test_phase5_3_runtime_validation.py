"""Phase 5.3 target-environment live runtime validation (PostgreSQL roles/migrations, Uvicorn SIGTERM, Poppler, Frontend)."""

from __future__ import annotations

import base64
import json
import os
import shutil
import signal
import socket
import subprocess
import time
import zlib
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.ai.ocr import CompositeOcrProvider, TesseractOcrProvider
from app.core.exceptions import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
PG_BIN = Path("/usr/lib/postgresql/15/bin")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _multipage_image_pdf(page_count: int) -> bytes:
    """Build a valid multi-page image-only PDF with zero embedded text streams."""
    objs: list[bytes] = []
    kids_refs = " ".join(f"{3 + i * 2} 0 R" for i in range(page_count))
    objs.append(b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n")
    objs.append(f"2 0 obj << /Type /Pages /Kids [{kids_refs}] /Count {page_count} >> endobj\n".encode("ascii"))
    compressed = zlib.compress(b"q 100 0 0 40 50 50 cm Q")
    for i in range(page_count):
        page_num = 3 + i * 2
        cont_num = page_num + 1
        objs.append(
            f"{page_num} 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 600 280] /Contents {cont_num} 0 R >> endobj\n".encode(
                "ascii"
            )
        )
        objs.append(
            f"{cont_num} 0 obj << /Length {len(compressed)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
            + compressed
            + b"\nendstream endobj\n"
        )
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


def test_live_init_roles_entrypoint_migrate_and_uvicorn_production_sigterm(tmp_path: Path):
    """Live verification of deploy/postgres/init-roles.sh, non-superuser migrations, entrypoint.sh, and SIGTERM."""
    initdb = PG_BIN / "initdb"
    pg_ctl = PG_BIN / "pg_ctl"
    psql = PG_BIN / "psql"
    if not initdb.exists() or not pg_ctl.exists():
        pytest.skip("PostgreSQL 15 binaries unavailable")

    pg_port = _free_port()
    data_dir = tmp_path / "pgdata"
    pg_log = tmp_path / "pg.log"

    subprocess.run(
        [str(initdb), "-D", str(data_dir), "-U", "postgres", "--auth=trust", "--encoding=UTF8", "--locale=C.UTF-8"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            str(pg_ctl),
            "-D",
            str(data_dir),
            "-l",
            str(pg_log),
            "-o",
            f"-p {pg_port} -h 127.0.0.1 -k {tmp_path} -c timezone=UTC",
            "-w",
            "start",
        ],
        check=True,
        capture_output=True,
    )

    try:
        # Simulate official postgres container creating POSTGRES_DB before initdb.d scripts
        subprocess.run(
            [str(psql), "-h", "127.0.0.1", "-p", str(pg_port), "-U", "postgres", "-d", "postgres", "-c", "CREATE DATABASE clientvault;"],
            check=True,
            capture_output=True,
        )

        mig_pw = "Phase53MigratorSecret99"
        app_pw = "Phase53AppRuntimeSecret99"
        init_env = os.environ.copy()
        init_env.update(
            {
                "PGHOST": "127.0.0.1",
                "PGPORT": str(pg_port),
                "POSTGRES_USER": "postgres",
                "POSTGRES_DB": "clientvault",
                "POSTGRES_MIGRATOR_USER": "clientvault_migrator",
                "POSTGRES_MIGRATOR_PASSWORD": mig_pw,
                "CLIENTVAULT_APP_DB_USER": "clientvault_app",
                "CLIENTVAULT_APP_DB_PASSWORD": app_pw,
            }
        )
        init_res = subprocess.run(
            ["bash", str(REPO_ROOT / "deploy/postgres/init-roles.sh")],
            env=init_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert init_res.returncode == 0, init_res.stderr

        # Verify DB owner and strict non-superuser / NOBYPASSRLS roles
        role_check = subprocess.run(
            [
                str(psql),
                "-h",
                "127.0.0.1",
                "-p",
                str(pg_port),
                "-U",
                "postgres",
                "-d",
                "clientvault",
                "-tAc",
                "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname='clientvault';"
                "SELECT rolname || ':' || rolsuper::text || ':' || rolbypassrls::text FROM pg_roles WHERE rolname IN ('clientvault_migrator', 'clientvault_app') ORDER BY rolname;",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        lines = [ln.strip() for ln in role_check.stdout.splitlines() if ln.strip()]
        assert lines[0] == "clientvault_migrator"
        assert "clientvault_app:false:false" in lines
        assert "clientvault_migrator:false:false" in lines

        # Run entrypoint.sh migrate as non-superuser clientvault_migrator
        venv_py = str(BACKEND_DIR / ".venv/bin/python")
        mig_env = os.environ.copy()
        mig_env.update(
            {
                "PYTHON_BIN": venv_py,
                "CLIENTVAULT_MIGRATOR_DATABASE_URL": f"postgresql+psycopg://clientvault_migrator:{mig_pw}@127.0.0.1:{pg_port}/clientvault",
            }
        )
        mig_res = subprocess.run(
            ["bash", str(BACKEND_DIR / "docker/entrypoint.sh"), "migrate"],
            cwd=str(BACKEND_DIR),
            env=mig_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert mig_res.returncode == 0, mig_res.stderr

        # Launch live uvicorn via entrypoint.sh in production mode (requiring clamd -> expect 503 not_ready)
        mfa_key = base64.urlsafe_b64encode(b"phase53-live-uvicorn-mfa-key-32b").decode("ascii")
        api_port = _free_port()
        api_env = os.environ.copy()
        api_env.update(
            {
                "PYTHON_BIN": venv_py,
                "CLIENTVAULT_BIND_HOST": "127.0.0.1",
                "CLIENTVAULT_PORT": str(api_port),
                "CLIENTVAULT_UVICORN_WORKERS": "1",
                "CLIENTVAULT_ENV": "production",
                "CLIENTVAULT_DOCS_ENABLED": "false",
                "CLIENTVAULT_CORS_ORIGINS": '["https://vault.example.com"]',
                "CLIENTVAULT_DATABASE_URL": f"postgresql+psycopg://clientvault_app:{app_pw}@127.0.0.1:{pg_port}/clientvault",
                "CLIENTVAULT_SESSION_COOKIE_SECURE": "true",
                "CLIENTVAULT_MFA_ENCRYPTION_KEY": mfa_key,
                "CLIENTVAULT_ENCRYPTION_KEY_ID": "prod-kms-v53",
                "CLIENTVAULT_RATE_LIMIT_REQUIRE_REDIS_IN_PROD": "false",
                "CLIENTVAULT_EVIDENCE_BASE_PATH": str(tmp_path / "evidence"),
                "CLIENTVAULT_BACKUP_DIR": str(tmp_path / "backups"),
                "CLIENTVAULT_AV_SCAN_ENABLED": "true",
                "CLIENTVAULT_AV_REQUIRE_DAEMON": "true",
                "CLIENTVAULT_CLAMD_HOST": "127.0.0.1",
                "CLIENTVAULT_CLAMD_PORT": str(_free_port()),
            }
        )

        t0 = time.perf_counter()
        proc = subprocess.Popen(
            ["bash", str(BACKEND_DIR / "docker/entrypoint.sh"), "api"],
            cwd=str(BACKEND_DIR),
            env=api_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            live_ok = False
            with httpx.Client(trust_env=False, timeout=2.0) as http_cli:
                for _ in range(120):
                    if proc.poll() is not None:
                        break
                    try:
                        r = http_cli.get(f"http://127.0.0.1:{api_port}/api/v1/health/live")
                        if r.status_code == 200:
                            live_ok = True
                            break
                    except Exception:
                        time.sleep(0.25)
                startup_s = time.perf_counter() - t0
                assert live_ok, "Live uvicorn failed to respond on /api/v1/health/live"

                # Readiness MUST fail closed (503) when av_require_daemon=true and clamd is unreachable
                r_ready = http_cli.get(f"http://127.0.0.1:{api_port}/api/v1/health/ready")
                assert r_ready.status_code == 503
                ready_body = r_ready.json()
                assert ready_body["status"] == "not_ready"
                checks = {c["name"]: c for c in ready_body["checks"]}
                assert checks["postgresql"]["status"] == "healthy"
                assert checks["background_jobs"]["status"] == "healthy"
                assert checks["clamav"]["status"] == "unhealthy"
                assert checks["clamav"]["required"] is True

                # OpenAPI docs disabled in production (404)
                r_docs = http_cli.get(f"http://127.0.0.1:{api_port}/api/v1/docs")
                assert r_docs.status_code == 404

            print(f"\nBENCHMARK_UVICORN_STARTUP: {startup_s:.3f}s")
        finally:
            proc.send_signal(signal.SIGTERM)
            out, _ = proc.communicate(timeout=15)
            assert proc.returncode in (0, -signal.SIGTERM), f"Unexpected exit {proc.returncode}: {out}"
            assert "ClientVault backend shutting down" in out
            assert "Application shutdown complete" in out
            assert app_pw not in out
            assert mig_pw not in out
            assert mfa_key not in out
    finally:
        subprocess.run([str(pg_ctl), "-D", str(data_dir), "-m", "immediate", "-w", "stop"], capture_output=True)


def test_live_poppler_multipage_rasterization_limits_and_benchmarks():
    """Verify real Poppler pdftoppm multi-page rasterization, page limits, and corrupt PDF honesty."""
    if not shutil.which("pdftoppm"):
        pytest.skip("pdftoppm binary not available")

    pdf_3p = _multipage_image_pdf(3)
    provider = CompositeOcrProvider(
        optical=TesseractOcrProvider(tesseract_binary="/nonexistent/tesseract", dpi=150)
    )

    t0 = time.perf_counter()
    doc_3p = provider.extract_document(
        content=pdf_3p, mime_type="application/pdf", filename="scan-3p.pdf", max_pages=10
    )
    elapsed_3p = time.perf_counter() - t0
    assert doc_3p.page_count == 3
    assert len(doc_3p.pages) == 3
    assert doc_3p.average_confidence == Decimal("0.0000")
    assert doc_3p.raw_text == ""
    assert any("3 page(s)" in w for w in doc_3p.warnings)

    # Page limit enforcement
    with pytest.raises(ValidationError):
        provider.extract_document(
            content=pdf_3p, mime_type="application/pdf", filename="scan-3p.pdf", max_pages=2
        )

    # Corrupted PDF fails honestly without fabricating text
    corrupt_res = provider.extract_document(
        content=b"%PDF-1.4\ncorrupt-stream-bytes", mime_type="application/pdf", filename="corrupt.pdf"
    )
    assert corrupt_res.raw_text == ""
    assert corrupt_res.average_confidence == Decimal("0.0000")
    assert any("failed" in w.lower() for w in corrupt_res.warnings)
    print(f"\nBENCHMARK_POPPLER_3PAGE_RASTERIZATION: {elapsed_3p:.3f}s")


def test_live_frontend_standalone_and_cv_ctl_lifecycle(tmp_path: Path):
    """Verify live Next.js standalone server /api/health + SIGTERM and cv-ctl.sh init-env/preflight."""
    standalone_js = REPO_ROOT / ".next/standalone/server.js"
    if not standalone_js.exists():
        pytest.skip(".next/standalone/server.js not built")

    fe_port = _free_port()
    fe_proc = subprocess.Popen(
        ["node", str(standalone_js)],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PORT": str(fe_port), "HOSTNAME": "127.0.0.1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        fe_ok = False
        with httpx.Client(trust_env=False, timeout=2.0) as http_cli:
            for _ in range(90):
                if fe_proc.poll() is not None:
                    break
                try:
                    r = http_cli.get(f"http://127.0.0.1:{fe_port}/api/health")
                    if r.status_code == 200:
                        payload = r.json()
                        assert payload["status"] == "ok"
                        assert payload["service"] == "clientvault-frontend"
                        fe_ok = True
                        break
                except Exception:
                    time.sleep(0.25)
        assert fe_ok, "Next.js standalone /api/health did not respond"
    finally:
        fe_proc.send_signal(signal.SIGTERM)
        fe_proc.communicate(timeout=10)

    # cv-ctl.sh init-env idempotency + preflight
    env_path = tmp_path / "cv_test.env"
    env_vars = {**os.environ, "ENV_FILE": str(env_path)}
    r1 = subprocess.run([str(REPO_ROOT / "deploy/scripts/cv-ctl.sh"), "init-env"], env=env_vars, capture_output=True, text=True)
    assert r1.returncode == 0, r1.stderr
    first_content = env_path.read_text(encoding="utf-8")
    r2 = subprocess.run([str(REPO_ROOT / "deploy/scripts/cv-ctl.sh"), "init-env"], env=env_vars, capture_output=True, text=True)
    assert r2.returncode == 0
    assert env_path.read_text(encoding="utf-8") == first_content
    r3 = subprocess.run([str(REPO_ROOT / "deploy/scripts/cv-ctl.sh"), "preflight"], env=env_vars, capture_output=True, text=True)
    assert r3.returncode == 0, r3.stderr + r3.stdout
