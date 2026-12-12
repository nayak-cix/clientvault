"""Phase 3 tests: Authentication, Argon2id, sessions, cookies, CSRF, reset, and abuse controls."""

from __future__ import annotations

import io
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.config import AppSettings
from app.main import create_app
from app.security.notifications import InMemoryEmailProvider
from app.security.passwords import PasswordHasherService
from app.security.tokens import hash_token
from tests.conftest import ClusterUrls, SeededTenants


def _build_test_app(
    pg_cluster: ClusterUrls,
    app_engine,
    *,
    secure_cookies: bool = False,
    login_max_account: int = 5,
    login_max_ip: int = 20,
    idle_minutes: int = 30,
):
    settings = AppSettings(
        env="test",
        database_url=pg_cluster.app_url,
        session_cookie_secure=secure_cookies,
        login_max_attempts_per_account=login_max_account,
        login_max_attempts_per_ip=login_max_ip,
        session_idle_timeout_minutes=idle_minutes,
        argon2_time_cost=1,
        argon2_memory_cost_kib=16384,
        argon2_parallelism=1,
    )
    email_provider = InMemoryEmailProvider()
    app = create_app(
        settings=settings,
        engine_override=app_engine,
        email_provider_override=email_provider,
    )
    return app, settings, email_provider


def _create_verified_user(
    app_session_factory: sessionmaker,
    *,
    email: str,
    password: str,
    firm_id: uuid.UUID | None = None,
    role_id: uuid.UUID | None = None,
    status: str = "active",
    verified: bool = True,
) -> tuple[uuid.UUID, uuid.UUID | None]:
    hasher = PasswordHasherService(time_cost=1, memory_cost_kib=16384, parallelism=1)
    pw_hash = hasher.hash_password(password)
    assert pw_hash.startswith("$argon2id$")

    uid = uuid.uuid4()
    mid = uuid.uuid4() if firm_id is not None else None
    now = datetime.now(timezone.utc) if verified else None

    s = app_session_factory()
    try:
        with s.begin():
            s.execute(
                text(
                    """
                    INSERT INTO users (id, email, full_name, password_hash, password_algo, status, email_verified_at)
                    VALUES (:id, :email, 'Phase3 User', :pw, 'argon2id', :status, :ev)
                    """
                ),
                {"id": uid, "email": email, "pw": pw_hash, "status": status, "ev": now},
            )
    finally:
        s.close()

    if firm_id is not None and role_id is not None and mid is not None:
        from app.db.session import tenant_session

        with tenant_session(app_session_factory, firm_id) as ts:
            ts.execute(
                text(
                    """
                    INSERT INTO firm_memberships (id, firm_id, user_id, role_id, status, joined_at)
                    VALUES (:mid, :fid, :uid, :rid, 'active', timezone('UTC', now()))
                    """
                ),
                {"mid": mid, "fid": firm_id, "uid": uid, "rid": role_id},
            )

    return uid, mid


def test_login_firm_context_rotation_csrf_and_logout(
    pg_cluster: ClusterUrls,
    app_engine,
    app_session_factory,
    seeded_tenants: SeededTenants,
) -> None:
    email = f"iam-{uuid.uuid4()}@arbor.example"
    password = "Correct-Passphrase-2026!"
    partner_role = uuid.UUID("10000000-0000-4000-8000-000000000002")
    _create_verified_user(
        app_session_factory,
        email=email,
        password=password,
        firm_id=seeded_tenants.firm_a_id,
        role_id=partner_role,
    )

    app, settings, _ = _build_test_app(pg_cluster, app_engine, secure_cookies=True)
    with TestClient(app, base_url="https://testserver") as client:
        # 1. Login without firm_identifier -> active_firm_id is None
        r_login = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password, "remember_me": True},
        )
        assert r_login.status_code == 200
        body = r_login.json()["data"]
        assert body["authenticated"] is True
        assert body["active_firm_id"] is None
        csrf_1 = body["csrf_token"]
        initial_cookie = client.cookies.get(settings.session_cookie_name)
        assert initial_cookie is not None

        # Verify cookie security attributes from Set-Cookie header
        set_cookies = r_login.headers.get_list("set-cookie")
        session_sc = next(c for c in set_cookies if f"{settings.session_cookie_name}=" in c)
        assert "HttpOnly" in session_sc
        assert "Secure" in session_sc
        assert "SameSite=lax" in session_sc

        # Ensure raw password/hash never appears in API response
        assert password not in r_login.text
        assert "$argon2id$" not in r_login.text

        # 2. List memberships under authenticated session
        r_mem = client.get("/api/v1/auth/memberships")
        assert r_mem.status_code == 200
        assert len(r_mem.json()["data"]) == 1
        assert r_mem.json()["data"][0]["firm_code"] == "arbor-co"

        # 3. CSRF enforcement on state-changing requests
        r_no_csrf = client.post(
            "/api/v1/auth/firm-context",
            json={"firm_id": str(seeded_tenants.firm_a_id)},
        )
        assert r_no_csrf.status_code == 403

        # 4. Select firm context -> rotates session token & CSRF token
        r_ctx = client.post(
            "/api/v1/auth/firm-context",
            json={"firm_id": str(seeded_tenants.firm_a_id)},
            headers={"X-CSRF-Token": csrf_1},
        )
        assert r_ctx.status_code == 200
        assert r_ctx.json()["data"]["active_firm_id"] == str(seeded_tenants.firm_a_id)
        csrf_2 = r_ctx.json()["data"]["csrf_token"]
        rotated_cookie = client.cookies.get(settings.session_cookie_name)
        assert rotated_cookie != initial_cookie

        # Old rotated-away session cookie must be rejected
        old_client = TestClient(app, base_url="https://testserver")
        old_client.cookies.set(settings.session_cookie_name, initial_cookie)
        assert old_client.get("/api/v1/auth/me").status_code == 401

        # 5. /me reflects active firm & role without internal permission dump
        r_me = client.get("/api/v1/auth/me")
        assert r_me.status_code == 200
        assert r_me.json()["data"]["active_role_code"] == "partner_approver"
        assert "permissions" not in r_me.json()["data"]

        # 6. Logout revokes session and clears cookies
        r_logout = client.post(
            "/api/v1/auth/logout",
            headers={"X-CSRF-Token": csrf_2},
        )
        assert r_logout.status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 401


def test_invalid_credentials_disabled_unverified_and_bruteforce_lockout(
    pg_cluster: ClusterUrls,
    app_engine,
    app_session_factory,
    seeded_tenants: SeededTenants,
) -> None:
    partner_role = uuid.UUID("10000000-0000-4000-8000-000000000002")
    unverified_email = f"unver-{uuid.uuid4()}@arbor.example"
    disabled_email = f"dis-{uuid.uuid4()}@arbor.example"
    locked_email = f"lock-{uuid.uuid4()}@arbor.example"
    pw = "Valid-Passphrase-2026!"

    _create_verified_user(
        app_session_factory,
        email=unverified_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=partner_role,
        status="pending_verification",
        verified=False,
    )
    _create_verified_user(
        app_session_factory,
        email=disabled_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=partner_role,
        status="disabled",
        verified=True,
    )
    _create_verified_user(
        app_session_factory,
        email=locked_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=partner_role,
        status="active",
        verified=True,
    )

    app, _, _ = _build_test_app(
        pg_cluster, app_engine, login_max_account=3, login_max_ip=50
    )
    with TestClient(app) as client:
        # Unknown, unverified, disabled, and wrong password all return identical generic 401 message (no enumeration)
        r_unk = client.post(
            "/api/v1/auth/login", json={"email": "nobody@arbor.example", "password": pw}
        )
        r_unv = client.post(
            "/api/v1/auth/login", json={"email": unverified_email, "password": pw}
        )
        r_dis = client.post(
            "/api/v1/auth/login", json={"email": disabled_email, "password": pw}
        )
        r_bad = client.post(
            "/api/v1/auth/login", json={"email": locked_email, "password": "wrong-password-1"}
        )
        for r in (r_unk, r_unv, r_dis, r_bad):
            assert r.status_code == 401
            assert r.json()["error"]["message"] == "Invalid credentials or account unavailable"

        # Repeated failures on locked_email trigger rate limit (429 + Retry-After) & account lockout
        client.post(
            "/api/v1/auth/login", json={"email": locked_email, "password": "wrong-password-2"}
        )
        client.post(
            "/api/v1/auth/login", json={"email": locked_email, "password": "wrong-password-3"}
        )
        r_429 = client.post(
            "/api/v1/auth/login", json={"email": locked_email, "password": pw}
        )
        assert r_429.status_code == 429
        assert "Retry-After" in r_429.headers


def test_session_expiry_revocation_password_change_and_reset_flows(
    pg_cluster: ClusterUrls,
    app_engine,
    app_session_factory,
    seeded_tenants: SeededTenants,
) -> None:
    partner_role = uuid.UUID("10000000-0000-4000-8000-000000000002")
    email = f"pwflow-{uuid.uuid4()}@arbor.example"
    old_pw = "Original-Passphrase-2026!"
    mid_pw = "Changed-Passphrase-2026!"
    new_pw = "Reset-Passphrase-2026!"

    uid, _ = _create_verified_user(
        app_session_factory,
        email=email,
        password=old_pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=partner_role,
    )

    app, settings, email_provider = _build_test_app(pg_cluster, app_engine)
    with TestClient(app) as client1, TestClient(app) as client2:
        # 1. Create two concurrent sessions
        r1 = client1.post(
            "/api/v1/auth/login",
            json={"email": email, "password": old_pw, "firm_identifier": "arbor-co"},
        )
        r2 = client2.post(
            "/api/v1/auth/login",
            json={"email": email, "password": old_pw, "firm_identifier": "arbor-co"},
        )
        assert r1.status_code == 200 and r2.status_code == 200
        csrf1 = r1.json()["data"]["csrf_token"]

        # List sessions shows 2 active sessions
        sessions_list = client1.get("/api/v1/auth/sessions").json()["data"]
        assert len(sessions_list) == 2

        # 2. Password change revokes client2's session & rotates client1's session
        r_chg = client1.post(
            "/api/v1/auth/password/change",
            json={"current_password": old_pw, "new_password": mid_pw},
            headers={"X-CSRF-Token": csrf1},
        )
        assert r_chg.status_code == 200
        assert client2.get("/api/v1/auth/me").status_code == 401
        assert client1.get("/api/v1/auth/me").status_code == 200

        # 3. Password reset request is enumeration-resistant (202 even for unknown email)
        r_unk = client1.post(
            "/api/v1/auth/password/reset-request",
            json={"email": "missing@arbor.example"},
        )
        assert r_unk.status_code == 202
        assert len(email_provider.sent) == 0

        r_req = client1.post(
            "/api/v1/auth/password/reset-request",
            json={"email": email},
        )
        assert r_req.status_code == 202
        assert len(email_provider.sent) == 1
        reset_token = email_provider.sent[0].action_token

        # Verify only cryptographic hash is stored in user_auth_tokens
        s = app_session_factory()
        try:
            with s.begin():
                stored_hash = s.execute(
                    text(
                        "SELECT token_hash FROM user_auth_tokens WHERE user_id = :u AND token_purpose = 'password_reset' AND consumed_at IS NULL"
                    ),
                    {"u": uid},
                ).scalar_one()
                assert stored_hash == hash_token(reset_token)
                assert stored_hash != reset_token
        finally:
            s.close()

        # 4. Complete password reset -> invalidates ALL active sessions (including client1!)
        r_conf = client1.post(
            "/api/v1/auth/password/reset-confirm",
            json={"token": reset_token, "new_password": new_pw},
        )
        assert r_conf.status_code == 200
        assert client1.get("/api/v1/auth/me").status_code == 401

        # 5. Single-use reset token cannot be reused
        r_reuse = client1.post(
            "/api/v1/auth/password/reset-confirm",
            json={"token": reset_token, "new_password": "Another-Password-2026!"},
        )
        assert r_reuse.status_code == 422

        # 6. Expired reset token rejected
        expired_tok = "expired-token-value-1234567890"
        s = app_session_factory()
        try:
            with s.begin():
                s.execute(
                    text(
                        """
                        INSERT INTO user_auth_tokens (user_id, token_purpose, token_hash, expires_at)
                        VALUES (:u, 'password_reset', :th, :exp)
                        """
                    ),
                    {
                        "u": uid,
                        "th": hash_token(expired_tok),
                        "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
                    },
                )
        finally:
            s.close()
        assert (
            client1.post(
                "/api/v1/auth/password/reset-confirm",
                json={"token": expired_tok, "new_password": "Another-Password-2026!"},
            ).status_code
            == 422
        )

        # 7. Session expiry enforcement (expired idle_expires_at -> 401)
        r_relogin = client1.post(
            "/api/v1/auth/login",
            json={"email": email, "password": new_pw, "firm_identifier": "arbor-co"},
        )
        assert r_relogin.status_code == 200
        s = app_session_factory()
        try:
            with s.begin():
                s.execute(
                    text(
                        "UPDATE user_sessions SET idle_expires_at = :past WHERE user_id = :u AND revoked_at IS NULL"
                    ),
                    {"past": datetime.now(timezone.utc) - timedelta(seconds=5), "u": uid},
                )
        finally:
            s.close()
        assert client1.get("/api/v1/auth/me").status_code == 401


def test_email_verification_and_no_credentials_logged(
    pg_cluster: ClusterUrls,
    app_engine,
    app_session_factory,
    seeded_tenants: SeededTenants,
) -> None:
    partner_role = uuid.UUID("10000000-0000-4000-8000-000000000002")
    email = f"verify-{uuid.uuid4()}@arbor.example"
    pw = "Verify-Passphrase-2026!"
    uid, _ = _create_verified_user(
        app_session_factory,
        email=email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=partner_role,
        status="pending_verification",
        verified=False,
    )

    app, _, email_provider = _build_test_app(pg_cluster, app_engine)
    stream = io.StringIO()
    root_cv = logging.getLogger("clientvault")
    handler = root_cv.handlers[0]
    old_stream = handler.stream
    handler.stream = stream

    try:
        with TestClient(app) as client:
            auth_svc = app.state.container
            from app.api.dependencies.container import get_auth_service

            # Issue verification token through AuthService
            from app.services.auth_service import AuthService

            svc = AuthService(
                session_factory=auth_svc.session_factory,
                settings=auth_svc.settings,
                password_hasher=auth_svc.password_hasher,
                rate_limiter=auth_svc.rate_limiter,
                email_provider=auth_svc.email_provider,
            )
            raw_tok = svc.issue_email_verification(user_id=uid, email=email)

            # Login fails prior to email verification
            assert (
                client.post(
                    "/api/v1/auth/login", json={"email": email, "password": pw}
                ).status_code
                == 401
            )

            # Verify email -> activates user
            r_ver = client.post("/api/v1/auth/email/verify", json={"token": raw_tok})
            assert r_ver.status_code == 200

            # Single-use verification token cannot be reused
            assert (
                client.post(
                    "/api/v1/auth/email/verify", json={"token": raw_tok}
                ).status_code
                == 422
            )

            # Login now succeeds
            r_ok = client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": pw, "firm_identifier": "arbor-co"},
            )
            assert r_ok.status_code == 200
            raw_cookie = client.cookies.get(auth_svc.settings.session_cookie_name)

        logs_text = stream.getvalue()
        assert pw not in logs_text
        assert raw_tok not in logs_text
        assert raw_cookie not in logs_text
    finally:
        handler.stream = old_stream
