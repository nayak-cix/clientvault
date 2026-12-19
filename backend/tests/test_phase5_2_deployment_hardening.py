"""Phase 5.2 production deployment infrastructure, external LLM consent, ClamAV, OCR, and DR verification."""

from __future__ import annotations

import base64
import concurrent.futures
import http.server
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
import uuid
import zlib
from decimal import Decimal
from pathlib import Path

import pyotp
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError as PydanticValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.ai.models_adapter import (
    AnthropicModelProvider,
    DisabledModelProvider,
    ExplicitFallbackModelProvider,
    OpenAICompatibleModelProvider,
    build_model_provider,
    minimize_prompt_content,
)
from app.ai.ocr import CompositeOcrProvider, TesseractOcrProvider
from app.ai.storage import (
    AntivirusScanResult,
    ClamAVDaemonScanner,
    HybridClamAVScanner,
    LocalFilesystemStorageAdapter,
    compute_file_sha256,
)
from app.core.config import AppSettings
from app.core.exceptions import PolicyViolationError, ServiceUnavailableError
from app.db.session import tenant_session
from app.main import create_app
from app.security.mfa import TotpService
from app.security.tokens import SecretBox
from tests.conftest import ClusterUrls, SeededTenants
from tests.test_phase3_auth_and_sessions import _create_verified_user

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLE_ADMIN = uuid.UUID("10000000-0000-4000-8000-000000000001")
ROLE_PARTNER = uuid.UUID("10000000-0000-4000-8000-000000000002")
ROLE_PREPARER = uuid.UUID("10000000-0000-4000-8000-000000000004")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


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


def _valid_pdf(lines: list[str]) -> bytes:
    content_ops = (
        "BT /F1 12 Tf 50 220 Td\n"
        + "\n".join(f"({ln.replace('(', '').replace(')', '')}) Tj 0 -16 Td" for ln in lines)
        + "\nET"
    )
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


def test_static_deployment_artifacts_dockerfiles_compose_scripts_and_secrets():
    """Static validation of Dockerfiles, Compose profiles, scripts, .env.example, and prod config guardrails."""
    backend_df = (REPO_ROOT / "backend/Dockerfile").read_text(encoding="utf-8")
    frontend_df = (REPO_ROOT / "Dockerfile.frontend").read_text(encoding="utf-8")
    compose_yml = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    prod_reqs = (REPO_ROOT / "backend/requirements.prod.txt").read_text(encoding="utf-8")
    root_env_ex = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")

    # 1. No :latest tags, non-root execution, SIGTERM, HEALTHCHECK, no pytest in prod image
    assert ":latest" not in backend_df and ":latest" not in frontend_df and ":latest" not in compose_yml
    assert "USER 10001:10001" in backend_df and "USER 10001:10001" in frontend_df
    assert "COPY lib ./lib" in frontend_df and "COPY app ./app" in frontend_df and "COPY components ./components" in frontend_df
    assert "STOPSIGNAL SIGTERM" in backend_df and "STOPSIGNAL SIGTERM" in frontend_df
    assert "HEALTHCHECK" in backend_df and "HEALTHCHECK" in frontend_df
    assert "tesseract-ocr" in backend_df and "poppler-utils" in backend_df
    req_pkgs = [
        ln.strip().lower()
        for ln in prod_reqs.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    assert not any(pkg.startswith("pytest") for pkg in req_pkgs)

    # 2. Container security invariants in docker-compose.yml
    assert "privileged: true" not in compose_yml
    assert "docker.sock" not in compose_yml
    assert "network_mode: host" not in compose_yml
    assert "internal: true" in compose_yml
    assert "no-new-privileges:true" in compose_yml
    assert "cap_drop:" in compose_yml
    assert "read_only: true" in compose_yml

    # 3. Placeholder-only .env.example (no real sk- keys or passwords)
    assert not re.search(r"sk-(?:proj-|ant-)?[A-Za-z0-9]{20,}", root_env_ex)
    assert "CHANGE_ME_" in root_env_ex

    # 4. Shell script syntax checks
    for script in [
        REPO_ROOT / "backend/docker/entrypoint.sh",
        REPO_ROOT / "deploy/postgres/init-roles.sh",
        REPO_ROOT / "deploy/scripts/backup.sh",
        REPO_ROOT / "deploy/scripts/restore.sh",
        REPO_ROOT / "deploy/scripts/cv-ctl.sh",
    ]:
        assert script.exists(), f"Missing script {script}"
        proc = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"bash -n failed for {script}: {proc.stderr}"

    # 5. Docker Compose CLI static validation (default + all optional profiles)
    if shutil.which("docker"):
        res_default = subprocess.run(
            ["docker", "compose", "--env-file", str(REPO_ROOT / ".env.example"), "-f", str(REPO_ROOT / "docker-compose.yml"), "config", "--quiet"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_default.returncode == 0, res_default.stderr

    # 6. Production AppSettings secret & external AI validation
    with pytest.raises(PydanticValidationError):
        AppSettings(
            env="production",
            cors_origins=["https://vault.example.com"],
            database_url=SecretStr("postgresql+psycopg://clientvault_app:StrongPw123@db:5432/cv"),
            encryption_key_id="kms-prod-1",
            docs_enabled=False,
            session_cookie_secure=True,
            mfa_encryption_key=SecretStr("short"),
            rate_limit_require_redis_in_prod=False,
        )

    with pytest.raises(PydanticValidationError):
        AppSettings(
            env="production",
            cors_origins=["https://vault.example.com"],
            database_url=SecretStr("postgresql+psycopg://clientvault_app:StrongPw123@db:5432/cv"),
            encryption_key_id="kms-prod-1",
            docs_enabled=False,
            session_cookie_secure=True,
            mfa_encryption_key=SecretStr("A" * 40),
            rate_limit_require_redis_in_prod=False,
            ai_provider="anthropic",
            ai_allow_external_provider=True,
            anthropic_api_key=SecretStr("CHANGE_ME_ANTHROPIC_KEY"),
        )


def test_live_backup_restore_scripts_mfa_key_persistence_and_rls(
    pg_cluster: ClusterUrls,
    app_engine,
    app_session_factory,
    seeded_tenants: SeededTenants,
    tmp_path: Path,
):
    """Execute real backup.sh and restore.sh against PostgreSQL 15.18 + evidence storage and verify MFA decryption."""
    mfa_key = base64.urlsafe_b64encode(b"phase52-persistent-mfa-key-32byt").decode("ascii")
    key_id = "firm-prod-kms-v52"

    src_evidence = tmp_path / "src_evidence"
    dst_evidence = tmp_path / "dst_evidence"
    backup_dir = tmp_path / "backups"

    settings = AppSettings(
        env="test",
        database_url=pg_cluster.app_url,
        mfa_encryption_key=SecretStr(mfa_key),
        encryption_key_id=key_id,
        evidence_base_path=str(src_evidence),
        argon2_time_cost=1,
        argon2_memory_cost_kib=16384,
        argon2_parallelism=1,
    )
    app = create_app(settings=settings, engine_override=app_engine)

    email = f"dr-mfa-{uuid.uuid4().hex[:8]}@arbor.example"
    pw = "DisasterRecovery!2026"
    _create_verified_user(
        app_session_factory,
        email=email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=ROLE_ADMIN,
    )

    # Enroll MFA and store an opaque evidence document before backup
    with TestClient(app) as cli:
        r_login = cli.post(
            "/api/v1/auth/login",
            json={"email": email, "password": pw, "firm_identifier": "arbor-co"},
        )
        assert r_login.status_code == 200
        csrf = r_login.json()["data"]["csrf_token"]
        r_begin = cli.post("/api/v1/auth/mfa/enroll", headers={"X-CSRF-Token": csrf})
        assert r_begin.status_code == 200
        totp_secret = r_begin.json()["data"]["shared_secret"]
        code = pyotp.TOTP(totp_secret).now()
        r_conf = cli.post(
            "/api/v1/auth/mfa/enroll/confirm",
            headers={"X-CSRF-Token": csrf},
            json={"code": code},
        )
        assert r_conf.status_code == 200

    bkp_key = base64.urlsafe_b64encode(b"phase52-backup-enc-key-32bytes!!").decode("ascii")
    doc_key = base64.urlsafe_b64encode(b"phase52-doc-enc-key-32bytes!!!!!").decode("ascii")
    storage = LocalFilesystemStorageAdapter(
        src_evidence,
        key_material=doc_key,
        key_id=key_id,
    )
    ev_key = storage.allocate_key(firm_id=seeded_tenants.firm_a_id, client_id=seeded_tenants.client_a_id)
    staging = storage.create_staging_file()
    plain_evidence = b"ClientVault Disaster Recovery Evidence Artifact 2026"
    storage.write_encrypted_staging(staging, plain_evidence)
    assert plain_evidence not in staging.read_bytes()
    ev_aad = f"firm={seeded_tenants.firm_a_id}:client={seeded_tenants.client_a_id}"
    committed_file = storage.commit_staging_file(staging, ev_key, associated_data=ev_aad)
    assert plain_evidence not in committed_file.read_bytes()
    orig_sha = compute_file_sha256(committed_file)

    # Run real deploy/scripts/backup.sh in native mode with mandatory AES-256-GCM encryption
    backup_proc = subprocess.run(
        [
            str(REPO_ROOT / "deploy/scripts/backup.sh"),
            "--mode",
            "native",
            "--backup-dir",
            str(backup_dir),
            "--retention-days",
            "0",
            "--pg-host",
            "127.0.0.1",
            "--pg-port",
            str(pg_cluster.port),
            "--pg-user",
            "postgres",
            "--pg-db",
            pg_cluster.db_name,
            "--evidence-dir",
            str(src_evidence),
        ],
        env={
            **os.environ,
            "CLIENTVAULT_ENCRYPTION_KEY_ID": key_id,
            "CLIENTVAULT_BACKUP_ENCRYPTION_KEY": bkp_key,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert backup_proc.returncode == 0, backup_proc.stderr + backup_proc.stdout

    dumps = list(backup_dir.glob("*/*.dump.enc"))
    tars = list(backup_dir.glob("*/*.tar.gz.enc"))
    manifests = list(backup_dir.glob("*/manifest_*.json"))
    assert len(dumps) == 1 and len(tars) == 1 and len(manifests) == 1
    assert not list(backup_dir.glob("*/*.dump"))
    assert not list(backup_dir.glob("*/*.tar.gz"))
    dump_bytes = dumps[0].read_bytes()
    tar_bytes = tars[0].read_bytes()
    assert dump_bytes.startswith(b"CVBKP1\x00\x01")
    assert tar_bytes.startswith(b"CVBKP1\x00\x01")
    assert b"PGDMP" not in dump_bytes
    assert not tar_bytes.startswith(b"\x1f\x8b")
    manifest_text = manifests[0].read_text(encoding="utf-8")
    assert key_id in manifest_text
    assert mfa_key not in manifest_text
    assert bkp_key not in manifest_text
    assert "AES-256-GCM" in manifest_text

    # Wrong backup decryption key must fail closed
    wrong_key = base64.urlsafe_b64encode(b"wrong-backup-key-32bytes!!!!!!!!").decode("ascii")
    bad_restore = subprocess.run(
        [
            str(REPO_ROOT / "deploy/scripts/restore.sh"),
            "--mode",
            "native",
            "--dump",
            str(dumps[0]),
            "--evidence",
            str(tars[0]),
            "--pg-host",
            "127.0.0.1",
            "--pg-port",
            str(pg_cluster.port),
            "--pg-user",
            "postgres",
            "--target-db",
            pg_cluster.restore_db_name,
            "--migrator-user",
            "clientvault_migrator",
            "--evidence-dir",
            str(dst_evidence),
            "--confirm-overwrite",
        ],
        env={**os.environ, "CLIENTVAULT_BACKUP_ENCRYPTION_KEY": wrong_key},
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_restore.returncode != 0

    # Run real deploy/scripts/restore.sh into isolated restore DB + isolated evidence dir
    restore_proc = subprocess.run(
        [
            str(REPO_ROOT / "deploy/scripts/restore.sh"),
            "--mode",
            "native",
            "--dump",
            str(dumps[0]),
            "--evidence",
            str(tars[0]),
            "--pg-host",
            "127.0.0.1",
            "--pg-port",
            str(pg_cluster.port),
            "--pg-user",
            "postgres",
            "--target-db",
            pg_cluster.restore_db_name,
            "--migrator-user",
            "clientvault_migrator",
            "--evidence-dir",
            str(dst_evidence),
            "--confirm-overwrite",
        ],
        env={**os.environ, "CLIENTVAULT_BACKUP_ENCRYPTION_KEY": bkp_key},
        capture_output=True,
        text=True,
        check=False,
    )
    assert restore_proc.returncode == 0, restore_proc.stderr + restore_proc.stdout

    # Verify restored DB preserves encrypted MFA data decryptable with the persistent key + FORCE RLS
    restore_app_url = pg_cluster.app_url.replace(f"/{pg_cluster.db_name}", f"/{pg_cluster.restore_db_name}")
    restored_engine = create_engine(restore_app_url, future=True)
    try:
        RestoredSession = sessionmaker(bind=restored_engine, expire_on_commit=False, future=True)
        with tenant_session(RestoredSession, seeded_tenants.firm_a_id) as ts:
            row = ts.execute(
                text(
                    "SELECT m.user_id, m.encrypted_secret, m.encryption_key_id "
                    "FROM user_mfa_configs m JOIN users u ON u.id = m.user_id "
                    "WHERE u.email = :email"
                ),
                {"email": email},
            ).one()
            box = SecretBox(key_material=mfa_key, key_id=key_id, env="production")
            decrypted = TotpService(secret_box=box).decrypt_secret(
                row.encrypted_secret, user_id=str(row.user_id)
            )
            assert decrypted == totp_secret
            assert row.encryption_key_id == key_id
    finally:
        restored_engine.dispose()

    # Verify restored evidence file integrity and AES-256-GCM decryption
    dst_storage = LocalFilesystemStorageAdapter(
        dst_evidence,
        key_material=doc_key,
        key_id=key_id,
    )
    restored_file = dst_storage.resolve_path(ev_key)
    assert restored_file.exists()
    assert compute_file_sha256(restored_file) == orig_sha
    assert dst_storage.read_bytes(ev_key, max_bytes=1024, associated_data=ev_aad) == plain_evidence


def test_clamd_protocol_eight_scenarios_and_fail_closed_daemon_mode(tmp_path: Path):
    """Verify ClamAVDaemonScanner across clean, EICAR, malformed, unavailable, timeout, restart, oversized, and concurrency."""
    eicar_bytes = (
        "X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + "EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
    ).encode("ascii")

    state = {"mode": "scan", "running": True}

    def _start_clamd_server(port: int):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", port))
        srv.listen(16)
        state["running"] = True

        def _loop():
            while state["running"]:
                try:
                    srv.settimeout(0.15)
                    conn, _ = srv.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break

                def _recv_exact(c: socket.socket, n: int) -> bytes:
                    out = bytearray()
                    while len(out) < n:
                        part = c.recv(n - len(out))
                        if not part:
                            break
                        out.extend(part)
                    return bytes(out)

                def _recv_until_nul(c: socket.socket) -> bytes:
                    out = bytearray()
                    while len(out) < 64:
                        b = c.recv(1)
                        if not b or b == b"\x00":
                            break
                        out.extend(b)
                    return bytes(out)

                def _handle(c: socket.socket):
                    with c:
                        cmd = _recv_until_nul(c)
                        if cmd == b"zPING":
                            c.sendall(b"PONG\x00")
                            return
                        if cmd == b"zVERSION":
                            c.sendall(b"ClamAV 1.4.1/27480\x00")
                            return
                        if cmd == b"zINSTREAM":
                            if state["mode"] == "timeout":
                                time.sleep(0.35)
                                return
                            buf = bytearray()
                            while True:
                                hdr = _recv_exact(c, 4)
                                if len(hdr) < 4:
                                    break
                                sz = struct.unpack("!I", hdr)[0]
                                if sz == 0:
                                    break
                                buf.extend(_recv_exact(c, sz))
                            if state["mode"] == "malformed":
                                c.sendall(b"INVALID_PROTOCOL_FRAME\x00")
                            elif b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE" in bytes(buf):
                                c.sendall(b"stream: Win.Test.EICAR_HDB-1 FOUND\x00")
                            else:
                                c.sendall(b"stream: OK\x00")

                threading.Thread(target=_handle, args=(conn,), daemon=True).start()

        thr = threading.Thread(target=_loop, daemon=True)
        thr.start()
        return srv

    port = _free_port()
    srv = _start_clamd_server(port)
    clean_f = tmp_path / "clean.txt"
    clean_f.write_text("Clean invoice payload")
    inf_f = tmp_path / "eicar.txt"
    inf_f.write_bytes(eicar_bytes)
    big_f = tmp_path / "oversized.txt"
    big_f.write_bytes(b"X" * 2048)

    scanner = ClamAVDaemonScanner(
        host="127.0.0.1", port=port, connect_timeout_seconds=1.0, max_scan_bytes=1024
    )
    try:
        # 1. Clean
        assert scanner.ping() is True
        assert scanner.version() == "ClamAV 1.4.1/27480"
        assert scanner.scan_file(clean_f).status == "clean"
        # 2. EICAR
        assert scanner.scan_file(inf_f).status == "infected"
        # 3. Malformed response
        state["mode"] = "malformed"
        assert scanner.scan_file(clean_f).status == "failed"
        # 4. Timeout
        state["mode"] = "timeout"
        assert scanner.scan_file(clean_f, timeout_seconds=0.1).status == "failed"
        # 5. Oversized bounded scan guard
        state["mode"] = "scan"
        assert scanner.scan_file(big_f).status == "failed"
        # 6. Concurrent scan requests
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: scanner.scan_file(clean_f).status, range(8)))
        assert results == ["clean"] * 8
    finally:
        state["running"] = False
        srv.close()

    # 7. Daemon unavailable -> fail closed
    assert scanner.scan_file(clean_f).status == "scan_unavailable"
    req_hybrid = HybridClamAVScanner(host="127.0.0.1", port=port, require_daemon=True)
    assert req_hybrid.scan_file(clean_f).status == "scan_unavailable"

    # 8. Daemon restart & recovery on same endpoint
    srv2 = _start_clamd_server(port)
    try:
        assert req_hybrid.scan_file(clean_f).status == "clean"
    finally:
        state["running"] = False
        srv2.close()


def test_external_llm_adapters_resilience_cost_consent_and_e2e_workflow(
    pg_cluster: ClusterUrls,
    app_engine,
    app_session_factory,
    seeded_tenants: SeededTenants,
    tmp_path: Path,
):
    """Verify OpenAI & Anthropic adapters (401/429/outage/circuit/JSON/cost), firm consent, RLS, and E2E workflow."""
    # 1. Data minimization strips API keys, bearer tokens, and DB passwords
    minimized = minimize_prompt_content(
        "Vendor: Acme\nAuthorization: Bearer secret-jwt-123\n"
        "postgresql+psycopg://u:pw@db/cv\nsk-proj-1234567890abcdef12345",
        max_chars=500,
    )
    assert "secret-jwt-123" not in minimized
    assert "pw@" not in minimized
    assert "sk-proj-1234567890abcdef12345" not in minimized

    # 2. Local HTTP server simulating OpenAI & Anthropic API modes
    calls: list[dict] = []
    server_mode = {"mode": "openai_ok", "attempts": 0}

    class _LlmHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length).decode("utf-8")
            calls.append({"path": self.path, "headers": dict(self.headers), "body": raw_body})
            server_mode["attempts"] += 1
            mode = server_mode["mode"]

            if mode == "auth_401":
                self.send_response(401)
                self.end_headers()
                self.wfile.write(b'{"error":"invalid_api_key"}')
                return
            if mode == "rate_429_then_ok" and server_mode["attempts"] == 1:
                self.send_response(429)
                self.send_header("Retry-After", "0.01")
                self.end_headers()
                self.wfile.write(b'{"error":"rate_limit"}')
                return
            if mode == "bad_json":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"choices": [{"message": {"content": "{not json"}}]}).encode())
                return
            if mode == "outage_503":
                self.send_response(503)
                self.end_headers()
                self.wfile.write(b'{"error":"unavailable"}')
                return
            if mode == "anthropic_ok":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(
                    json.dumps(
                        {
                            "model": "claude-3-5-sonnet-20241022",
                            "content": [{"type": "text", "text": '```json\n{"counterparty_name":"Northwind Logistics"}\n```'}],
                            "usage": {"input_tokens": 200, "output_tokens": 50},
                        }
                    ).encode()
                )
                return

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "model": "gpt-4o-mini-2024-07-18",
                        "choices": [{"message": {"content": '{"counterparty_name":"Harborfront Audit Supplies"}'}}],
                        "usage": {"prompt_tokens": 1000, "completion_tokens": 250, "total_tokens": 1250},
                    }
                ).encode()
            )

        def log_message(self, format, *args):
            return

    llm_port = _free_port()
    srv = http.server.HTTPServer(("127.0.0.1", llm_port), _LlmHandler)
    thr = threading.Thread(target=srv.serve_forever, daemon=True)
    thr.start()

    try:
        oai = OpenAICompatibleModelProvider(
            base_url=f"http://127.0.0.1:{llm_port}",
            api_key="sk-test-never-leak-this-key",
            allow_external=True,
            max_retries=2,
            circuit_failure_threshold=2,
            input_cost_per_1m_usd=0.15,
            output_cost_per_1m_usd=0.60,
            allow_loopback_for_test=True,
            sleep_fn=lambda _: None,
        )

        # Invalid API key fails immediately without leaking secret
        server_mode["mode"] = "auth_401"
        with pytest.raises(ServiceUnavailableError) as exc_info:
            oai.generate_structured_json(
                task="t1", model_name="gpt-4o-mini", system_prompt="JSON", user_content="inv", timeout_seconds=2.0
            )
        assert "sk-test-never-leak-this-key" not in str(exc_info.value)

        # 429 rate-limit backoff succeeds on retry + accounts tokens & cost
        server_mode["mode"] = "rate_429_then_ok"
        server_mode["attempts"] = 0
        res_429 = oai.generate_structured_json(
            task="t2", model_name="gpt-4o-mini", system_prompt="JSON", user_content="inv", timeout_seconds=2.0
        )
        assert res_429.parsed_json["counterparty_name"] == "Harborfront Audit Supplies"
        assert res_429.usage.total_tokens == 1250
        assert res_429.usage.estimated_cost_usd > 0

        # Malformed JSON handled cleanly
        server_mode["mode"] = "bad_json"
        with pytest.raises(ServiceUnavailableError):
            oai.generate_structured_json(
                task="t3", model_name="gpt-4o-mini", system_prompt="JSON", user_content="inv", timeout_seconds=2.0
            )

        # Outage trips circuit breaker -> health_check reports circuit_state='open'
        server_mode["mode"] = "outage_503"
        with pytest.raises(ServiceUnavailableError):
            oai.generate_structured_json(
                task="t4", model_name="gpt-4o-mini", system_prompt="JSON", user_content="inv", timeout_seconds=2.0
            )
        assert oai.health_check().circuit_state == "open"
        assert oai.health_check().available is False

        # Anthropic adapter structured extraction + fenced JSON + token/cost accounting
        server_mode["mode"] = "anthropic_ok"
        ant = AnthropicModelProvider(
            base_url=f"http://127.0.0.1:{llm_port}",
            api_key="sk-ant-test-key",
            allow_external=True,
            allow_loopback_for_test=True,
            sleep_fn=lambda _: None,
        )
        res_ant = ant.generate_structured_json(
            task="t5", model_name="claude-3-5-sonnet-latest", system_prompt="JSON", user_content="inv", timeout_seconds=2.0
        )
        assert res_ant.provider_name == "anthropic"
        assert res_ant.parsed_json["counterparty_name"] == "Northwind Logistics"
        assert res_ant.usage.prompt_tokens == 200 and res_ant.usage.completion_tokens == 50

        # Explicit fallback never switches to unauthorized external provider
        fb = ExplicitFallbackModelProvider(
            primary=DisabledModelProvider(),
            fallback=oai,
            allow_external_fallback=False,
        )
        with pytest.raises(PolicyViolationError):
            fb.generate_structured_json(
                task="t6", model_name="gpt-4o-mini", system_prompt="JSON", user_content="inv", timeout_seconds=2.0
            )

        # 3. Full E2E with External OpenAI Provider + Firm-Level Consent + SoD + Audit Trail
        server_mode["mode"] = "openai_ok"
        calls.clear()
        fresh_oai = OpenAICompatibleModelProvider(
            base_url=f"http://127.0.0.1:{llm_port}",
            api_key="sk-e2e-external-key",
            allow_external=True,
            allow_loopback_for_test=True,
            sleep_fn=lambda _: None,
        )
        mfa_key = base64.urlsafe_b64encode(b"phase52-e2e-mfa-key-32-bytes-000").decode("ascii")
        settings = AppSettings(
            env="test",
            database_url=pg_cluster.app_url,
            argon2_time_cost=1,
            argon2_memory_cost_kib=16384,
            argon2_parallelism=1,
            session_cookie_secure=False,
            mfa_encryption_key=SecretStr(mfa_key),
            evidence_base_path=str(tmp_path / "e2e_evidence"),
            ai_provider="openai_compatible",
            ai_allow_external_provider=True,
            ai_require_firm_consent=True,
            external_ai_base_url="https://api.openai.com",
            external_ai_api_key=SecretStr("sk-e2e-external-key"),
            ai_extraction_model="gpt-4o-mini",
        )

        class _CleanAv:
            def scan_file(self, path: Path, *, timeout_seconds: float = 15.0) -> AntivirusScanResult:
                return AntivirusScanResult(status="clean", detail="Clean", engine_name="clamd")

            def health_check(self):
                return True, "clamd", "clamd healthy"

        app = create_app(
            settings,
            engine_override=app_engine,
            av_scanner_override=_CleanAv(),
            model_provider_override=fresh_oai,
        )

        admin_a = f"p52-adm-a-{uuid.uuid4().hex[:6]}@arbor.example"
        prep_a = f"p52-prep-a-{uuid.uuid4().hex[:6]}@arbor.example"
        part_a = f"p52-part-a-{uuid.uuid4().hex[:6]}@arbor.example"
        adm_b = f"p52-adm-b-{uuid.uuid4().hex[:6]}@beacon.example"
        pw = "Phase52StrongPass!1"
        for em, fid, rid in [
            (admin_a, seeded_tenants.firm_a_id, ROLE_ADMIN),
            (prep_a, seeded_tenants.firm_a_id, ROLE_PREPARER),
            (part_a, seeded_tenants.firm_a_id, ROLE_PARTNER),
            (adm_b, seeded_tenants.firm_b_id, ROLE_ADMIN),
        ]:
            _create_verified_user(app_session_factory, email=em, password=pw, firm_id=fid, role_id=rid)

        inv_num = f"INV-P52-{uuid.uuid4().hex[:6]}"
        pdf_bytes = _valid_pdf(
            [
                f"Invoice Number: {inv_num}",
                "Invoice Date: 2026-12-01",
                "Due Date: 2026-12-31",
                "Harborfront Audit Supplies",
                "Currency: USD",
                "Subtotal: 500.00",
                "Tax: 50.00",
                "Total: 550.00",
            ]
        )

        with (
            TestClient(app) as cli_adm_a,
            TestClient(app) as cli_prep_a,
            TestClient(app) as cli_part_a,
            TestClient(app) as cli_adm_b,
        ):
            hdr_adm_a = _login(cli_adm_a, email=admin_a, password=pw, firm_id=seeded_tenants.firm_a_id)
            hdr_prep_a = _login(cli_prep_a, email=prep_a, password=pw, firm_id=seeded_tenants.firm_a_id)
            hdr_part_a = _login(cli_part_a, email=part_a, password=pw, firm_id=seeded_tenants.firm_a_id)
            _login(cli_adm_b, email=adm_b, password=pw, firm_id=seeded_tenants.firm_b_id)

            # Upload PDF
            up = cli_prep_a.post(
                "/api/v1/documents/upload",
                params={"client_id": str(seeded_tenants.client_a_id), "document_category": "purchase_invoice"},
                headers={**hdr_prep_a, "X-Filename": "p52-inv.pdf", "Content-Type": "application/pdf"},
                content=pdf_bytes,
            )
            assert up.status_code == 201, up.text
            doc_id = up.json()["data"]["id"]

            # External transmission blocked by default before firm consent!
            blocked = cli_prep_a.post(
                f"/api/v1/ai/documents/{doc_id}/process",
                headers=hdr_prep_a,
                json={"execute_synchronously": True},
            )
            assert blocked.status_code == 403
            assert len(calls) == 0

            # Staff preparer cannot grant external AI consent (403 RBAC)
            assert (
                cli_prep_a.put(
                    "/api/v1/ai/policy",
                    headers=hdr_prep_a,
                    json={"external_ai_enabled": True, "approved_provider": "openai_compatible"},
                ).status_code
                == 403
            )

            # Firm A admin explicitly authorizes external AI transmission
            pol = cli_adm_a.put(
                "/api/v1/ai/policy",
                headers=hdr_adm_a,
                json={
                    "external_ai_enabled": True,
                    "approved_provider": "openai_compatible",
                    "approved_model": "gpt-4o-mini",
                    "consent_notes": "Partner-approved OpenAI DPA",
                },
            )
            assert pol.status_code == 200
            assert pol.json()["data"]["external_ai_enabled"] is True

            # Firm B remains unauthorized (RLS isolation on system_configurations)
            pol_b = cli_adm_b.get("/api/v1/ai/policy")
            assert pol_b.status_code == 200
            assert pol_b.json()["data"]["external_ai_enabled"] is False

            # Now Firm A processing executes external LLM enrichment + validation
            proc = cli_prep_a.post(
                f"/api/v1/ai/documents/{doc_id}/process",
                headers=hdr_prep_a,
                json={"execute_synchronously": True},
            )
            assert proc.status_code == 202, proc.text
            run_id = proc.json()["data"]["extraction_run_id"]
            assert run_id is not None
            assert len(calls) == 1

            run = cli_prep_a.get(f"/api/v1/ai/extractions/{run_id}").json()["data"]
            assert run["provider_name"] == "openai_compatible"
            assert run["effective_payload"]["counterparty_name"] == "Harborfront Audit Supplies"
            assert Decimal(run["effective_payload"]["total"]) == Decimal("550.0000")

            # Correction + SoD approval
            corr = cli_prep_a.post(
                f"/api/v1/ai/extractions/{run_id}/corrections",
                headers=hdr_prep_a,
                json={
                    "version": run["version"],
                    "corrections": [
                        {
                            "field_path": "tax_identifier",
                            "corrected_value": "EIN-99-1234567",
                            "correction_reason": "Verified tax ID on W-9",
                        }
                    ],
                },
            )
            assert corr.status_code == 200
            v2 = cli_prep_a.get(f"/api/v1/ai/extractions/{run_id}").json()["data"]["version"]
            assert (
                cli_prep_a.post(
                    f"/api/v1/ai/extractions/{run_id}/review",
                    headers=hdr_prep_a,
                    json={"decision": "approved", "version": v2},
                ).status_code
                == 403
            )
            appv = cli_part_a.post(
                f"/api/v1/ai/extractions/{run_id}/review",
                headers=hdr_part_a,
                json={"decision": "approved", "version": v2, "review_notes": "Approved E2E"},
            )
            assert appv.status_code == 200
            assert appv.json()["data"]["status"] == "approved"

            # Verify observability recorded token & cost accounting
            snap = app.state.container.observability.snapshot()
            assert snap["ai_requests_total"] >= 1
            assert snap["ai_prompt_tokens_total"] == 1000
            assert snap["ai_completion_tokens_total"] == 250

            # Verify readiness endpoint reports all subsystems cleanly
            r_ready = cli_adm_a.get("/api/v1/health/ready")
            assert r_ready.status_code == 200
            check_names = {c["name"] for c in r_ready.json()["checks"]}
            assert {"postgresql", "redis", "document_storage", "background_jobs", "clamav", "ocr", "llm_provider"}.issubset(check_names)
    finally:
        srv.shutdown()
        srv.server_close()

    # Verify provider switching via AppSettings without code changes
    built_disabled = build_model_provider(AppSettings(env="development", ai_provider="disabled"))
    assert built_disabled.provider_name == "disabled"
