"""Phase 3 tests: MFA (TOTP + recovery codes), RBAC, tenant isolation, and privilege escalation."""

from __future__ import annotations

import uuid

import pyotp
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import AppSettings
from app.db.session import tenant_session
from app.main import create_app
from app.security.notifications import InMemoryEmailProvider
from app.security.passwords import PasswordHasherService
from tests.conftest import ClusterUrls, SeededTenants
from tests.test_phase3_auth_and_sessions import _create_verified_user


def _make_mfa_app(pg_cluster: ClusterUrls, app_engine, *, mfa_max_attempts: int = 5):
    settings = AppSettings(
        env="test",
        database_url=pg_cluster.app_url,
        mfa_encryption_key="test-phase3-mfa-encryption-key-material",
        mfa_max_attempts_per_window=mfa_max_attempts,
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


def test_totp_enrollment_replay_protection_recovery_codes_and_rate_limit(
    pg_cluster: ClusterUrls,
    app_engine,
    app_session_factory,
    seeded_tenants: SeededTenants,
) -> None:
    email = f"mfa-{uuid.uuid4()}@arbor.example"
    password = "Mfa-Strong-Passphrase-2026!"
    admin_role = uuid.UUID("10000000-0000-4000-8000-000000000001")
    uid, _ = _create_verified_user(
        app_session_factory,
        email=email,
        password=password,
        firm_id=seeded_tenants.firm_a_id,
        role_id=admin_role,
    )

    app, settings, _ = _make_mfa_app(pg_cluster, app_engine, mfa_max_attempts=3)
    with TestClient(app) as client:
        r_login = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password, "firm_identifier": "arbor-co"},
        )
        assert r_login.status_code == 200
        csrf = r_login.json()["data"]["csrf_token"]

        # 1. Begin enrollment -> MFA remains inactive until confirmed
        r_begin = client.post("/api/v1/auth/mfa/enroll", headers={"X-CSRF-Token": csrf})
        assert r_begin.status_code == 200
        secret = r_begin.json()["data"]["shared_secret"]
        assert "otpauth://totp/" in r_begin.json()["data"]["provisioning_uri"]

        # Stored secret in DB must be encrypted (not plaintext base32 secret)
        s = app_session_factory()
        try:
            with s.begin():
                enc = s.execute(
                    text("SELECT encrypted_secret FROM user_mfa_configs WHERE user_id = :u"),
                    {"u": uid},
                ).scalar_one()
                assert secret not in enc
                assert enc.startswith("v1:")
        finally:
            s.close()

        assert client.get("/api/v1/auth/security-status").json()["data"]["mfa_enabled"] is False

        # 2. Confirm enrollment with valid TOTP code -> returns 10 single-use recovery codes
        totp = pyotp.TOTP(secret)
        code_1 = totp.now()
        r_conf = client.post(
            "/api/v1/auth/mfa/enroll/confirm",
            json={"code": code_1},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_conf.status_code == 200
        recovery_codes = r_conf.json()["data"]["recovery_codes"]
        assert len(recovery_codes) == 10
        assert client.get("/api/v1/auth/security-status").json()["data"]["mfa_enabled"] is True

        # Logout
        client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})

        # 3. Login now requires MFA challenge; mfa_pending session cannot access /me
        r_chal = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password, "firm_identifier": "arbor-co"},
        )
        assert r_chal.status_code == 200
        assert r_chal.json()["data"]["authenticated"] is False
        assert r_chal.json()["data"]["mfa_required"] is True
        chal_csrf = r_chal.json()["data"]["csrf_token"]
        chal_cookie = client.cookies.get(settings.session_cookie_name)

        assert client.get("/api/v1/auth/me").status_code == 401

        # 4. Same TOTP code from enrollment step is rejected (replay protection)
        r_replay = client.post(
            "/api/v1/auth/mfa/verify",
            json={"code": code_1},
            headers={"X-CSRF-Token": chal_csrf},
        )
        assert r_replay.status_code == 401

        # Invalid TOTP code fails and increments MFA rate limit
        assert (
            client.post(
                "/api/v1/auth/mfa/verify",
                json={"code": "000000"},
                headers={"X-CSRF-Token": chal_csrf},
            ).status_code
            == 401
        )

        # 5. Recovery code completes challenge, rotates session, and is strictly single-use
        rec_code = recovery_codes[0]
        r_rec = client.post(
            "/api/v1/auth/mfa/recover",
            json={"recovery_code": rec_code},
            headers={"X-CSRF-Token": chal_csrf},
        )
        assert r_rec.status_code == 200
        assert r_rec.json()["data"]["authenticated"] is True
        new_cookie = client.cookies.get(settings.session_cookie_name)
        assert new_cookie != chal_cookie
        assert client.get("/api/v1/auth/me").status_code == 200
        new_csrf = r_rec.json()["data"]["csrf_token"]

        # Reusing the same recovery code must fail (4th attempt hits rate limit 429 or 401)
        client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": new_csrf})
        r_chal2 = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password, "firm_identifier": "arbor-co"},
        )
        chal2_csrf = r_chal2.json()["data"]["csrf_token"]
        r_rec_reuse = client.post(
            "/api/v1/auth/mfa/recover",
            json={"recovery_code": rec_code},
            headers={"X-CSRF-Token": chal2_csrf},
        )
        assert r_rec_reuse.status_code == 429  # 4th MFA attempt in window triggers rate limit


def test_rbac_authorization_invitations_escalation_and_cross_firm_denial(
    pg_cluster: ClusterUrls,
    app_engine,
    app_session_factory,
    seeded_tenants: SeededTenants,
) -> None:
    firm_admin_role = uuid.UUID("10000000-0000-4000-8000-000000000001")
    partner_role = uuid.UUID("10000000-0000-4000-8000-000000000002")
    preparer_role = uuid.UUID("10000000-0000-4000-8000-000000000004")

    admin_a_email = f"admin-a-{uuid.uuid4()}@arbor.example"
    admin_b_email = f"admin-b-{uuid.uuid4()}@beacon.example"
    prep_a_email = f"prep-a-{uuid.uuid4()}@arbor.example"
    multi_email = f"multi-{uuid.uuid4()}@shared.example"
    pw = "Rbac-Strong-Passphrase-2026!"

    admin_a_id, admin_a_mid = _create_verified_user(
        app_session_factory,
        email=admin_a_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=firm_admin_role,
    )
    _create_verified_user(
        app_session_factory,
        email=admin_b_email,
        password=pw,
        firm_id=seeded_tenants.firm_b_id,
        role_id=firm_admin_role,
    )
    prep_a_id, prep_a_mid = _create_verified_user(
        app_session_factory,
        email=prep_a_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=preparer_role,
    )
    multi_id, multi_a_mid = _create_verified_user(
        app_session_factory,
        email=multi_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=preparer_role,
    )
    # Give multi-user an active membership in Firm B too
    multi_b_mid = uuid.uuid4()
    with tenant_session(app_session_factory, seeded_tenants.firm_b_id) as ts:
        ts.execute(
            text(
                """
                INSERT INTO firm_memberships (id, firm_id, user_id, role_id, status, joined_at)
                VALUES (:mid, :fid, :uid, :rid, 'active', timezone('UTC', now()))
                """
            ),
            {"mid": multi_b_mid, "fid": seeded_tenants.firm_b_id, "uid": multi_id, "rid": preparer_role},
        )

    app, _, email_provider = _make_mfa_app(pg_cluster, app_engine)
    with TestClient(app) as client_a, TestClient(app) as client_prep, TestClient(app) as client_b:
        # Unauthenticated request denied
        assert client_a.get("/api/v1/auth/me").status_code == 401

        r_a = client_a.post(
            "/api/v1/auth/login",
            json={"email": admin_a_email, "password": pw, "firm_identifier": "arbor-co"},
        )
        csrf_a = r_a.json()["data"]["csrf_token"]

        r_p = client_prep.post(
            "/api/v1/auth/login",
            json={"email": prep_a_email, "password": pw, "firm_identifier": "arbor-co"},
        )
        csrf_p = r_p.json()["data"]["csrf_token"]

        r_b = client_b.post(
            "/api/v1/auth/login",
            json={"email": admin_b_email, "password": pw, "firm_identifier": "beacon-llp"},
        )
        csrf_b = r_b.json()["data"]["csrf_token"]

        # 1. Preparer lacks users:manage permission -> 403
        assert (
            client_prep.post(
                "/api/v1/auth/invitations",
                json={"email": "new@arbor.example", "role_id": str(preparer_role)},
                headers={"X-CSRF-Token": csrf_p},
            ).status_code
            == 403
        )

        # 2. Firm A admin invites a new user as staff_preparer, user registers via invitation
        invited_email = f"invited-{uuid.uuid4()}@arbor.example"
        r_inv = client_a.post(
            "/api/v1/auth/invitations",
            json={"email": invited_email, "role_id": str(preparer_role)},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r_inv.status_code == 201
        inv_token = email_provider.sent[-1].action_token

        r_acc = client_a.post(
            "/api/v1/auth/invitations/accept",
            json={
                "token": inv_token,
                "full_name": "Invited Staff",
                "password": "Invited-User-Passphrase-2026!",
            },
        )
        assert r_acc.status_code == 200

        # 3. Custom role creation + permission grant/revoke + anti-privilege-escalation
        r_role = client_a.post(
            "/api/v1/auth/roles",
            json={"code": "delegated_admin", "name": "Delegated Admin"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r_role.status_code == 201
        custom_role_id = r_role.json()["data"]["id"]

        assert (
            client_a.post(
                f"/api/v1/auth/roles/{custom_role_id}/permissions",
                json={"permission_code": "users:manage"},
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 200
        )

        # Assign delegated_admin (only has users:manage) to prep_a
        assert (
            client_a.patch(
                f"/api/v1/auth/memberships/{prep_a_mid}/role",
                json={"role_id": custom_role_id},
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 200
        )

        # System roles cannot be modified even by firm_admin
        assert (
            client_a.post(
                f"/api/v1/auth/roles/{preparer_role}/permissions",
                json={"permission_code": "users:manage"},
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 403
        )

        # Delegated admin (who has users:manage but NOT retention:manage) CANNOT grant firm_admin (privilege escalation!)
        assert (
            client_prep.post(
                "/api/v1/auth/invitations",
                json={"email": "esc@arbor.example", "role_id": str(firm_admin_role)},
                headers={"X-CSRF-Token": csrf_p},
            ).status_code
            == 403
        )

        # 4. Cross-firm denial: Firm B admin cannot revoke Firm A membership, assign Firm A custom role, or switch to Firm A
        assert (
            client_b.post(
                f"/api/v1/auth/memberships/{prep_a_mid}/revoke",
                headers={"X-CSRF-Token": csrf_b},
            ).status_code
            == 404
        )
        assert (
            client_b.post(
                "/api/v1/auth/firm-context",
                json={"firm_id": str(seeded_tenants.firm_a_id)},
                headers={"X-CSRF-Token": csrf_b},
            ).status_code
            == 403
        )
        assert (
            client_b.post(
                f"/api/v1/auth/roles/{custom_role_id}/permissions",
                json={"permission_code": "exceptions:read"},
                headers={"X-CSRF-Token": csrf_b},
            ).status_code
            == 404
        )

        # 5. Multi-firm user cannot be globally suspended by Firm A admin (must revoke Firm A membership instead)
        assert (
            client_a.post(
                f"/api/v1/auth/users/{multi_id}/suspend",
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 403
        )

        # 6. Revoking prep_a's membership immediately terminates prep_a's active session
        assert client_prep.get("/api/v1/auth/me").status_code == 200
        assert (
            client_a.post(
                f"/api/v1/auth/memberships/{prep_a_mid}/revoke",
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 200
        )
        assert client_prep.get("/api/v1/auth/me").status_code == 401


def test_recovery_code_single_use_and_mfa_disable(
    pg_cluster: ClusterUrls,
    app_engine,
    app_session_factory,
    seeded_tenants: SeededTenants,
) -> None:
    email = f"mfadis-{uuid.uuid4()}@arbor.example"
    password = "Mfa-Disable-Passphrase-2026!"
    admin_role = uuid.UUID("10000000-0000-4000-8000-000000000001")
    _create_verified_user(
        app_session_factory,
        email=email,
        password=password,
        firm_id=seeded_tenants.firm_a_id,
        role_id=admin_role,
    )

    app, _, _ = _make_mfa_app(pg_cluster, app_engine, mfa_max_attempts=10)
    with TestClient(app) as client:
        r_login = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password, "firm_identifier": "arbor-co"},
        )
        csrf = r_login.json()["data"]["csrf_token"]
        secret = client.post(
            "/api/v1/auth/mfa/enroll", headers={"X-CSRF-Token": csrf}
        ).json()["data"]["shared_secret"]
        totp = pyotp.TOTP(secret)
        codes = client.post(
            "/api/v1/auth/mfa/enroll/confirm",
            json={"code": totp.now()},
            headers={"X-CSRF-Token": csrf},
        ).json()["data"]["recovery_codes"]
        client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})

        # Complete login via recovery code #1
        r_c1 = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password, "firm_identifier": "arbor-co"},
        )
        c1_csrf = r_c1.json()["data"]["csrf_token"]
        r_ok = client.post(
            "/api/v1/auth/mfa/recover",
            json={"recovery_code": codes[0]},
            headers={"X-CSRF-Token": c1_csrf},
        )
        assert r_ok.status_code == 200
        ok_csrf = r_ok.json()["data"]["csrf_token"]
        client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": ok_csrf})

        # Reusing recovery code #1 must fail with 401
        r_c2 = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password, "firm_identifier": "arbor-co"},
        )
        c2_csrf = r_c2.json()["data"]["csrf_token"]
        assert (
            client.post(
                "/api/v1/auth/mfa/recover",
                json={"recovery_code": codes[0]},
                headers={"X-CSRF-Token": c2_csrf},
            ).status_code
            == 401
        )

        # Complete with recovery code #2, then disable MFA
        r_ok2 = client.post(
            "/api/v1/auth/mfa/recover",
            json={"recovery_code": codes[1]},
            headers={"X-CSRF-Token": c2_csrf},
        )
        assert r_ok2.status_code == 200
        ok2_csrf = r_ok2.json()["data"]["csrf_token"]

        # Ensure TOTP step advances beyond enrollment step before disabling
        import time

        totp_disable = pyotp.TOTP(secret)
        code_for_disable = totp_disable.at(time.time() + 30)
        r_dis = client.post(
            "/api/v1/auth/mfa/disable",
            json={"current_password": password, "totp_code": code_for_disable},
            headers={"X-CSRF-Token": ok2_csrf},
        )
        assert r_dis.status_code == 200
        status_payload = client.get("/api/v1/auth/security-status").json()["data"]
        assert status_payload["mfa_enabled"] is False
        assert status_payload["recovery_codes_remaining"] == 0


def test_account_lifecycle_suspend_reactivate_deactivate_and_admin_session_revoke(
    pg_cluster: ClusterUrls,
    app_engine,
    app_session_factory,
    seeded_tenants: SeededTenants,
) -> None:
    admin_role = uuid.UUID("10000000-0000-4000-8000-000000000001")
    preparer_role = uuid.UUID("10000000-0000-4000-8000-000000000004")

    admin_email = f"lc-admin-{uuid.uuid4()}@arbor.example"
    user_email = f"lc-user-{uuid.uuid4()}@arbor.example"
    pw = "Lifecycle-Passphrase-2026!"

    _create_verified_user(
        app_session_factory,
        email=admin_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=admin_role,
    )
    target_uid, _ = _create_verified_user(
        app_session_factory,
        email=user_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=preparer_role,
    )

    app, _, _ = _make_mfa_app(pg_cluster, app_engine)
    with TestClient(app) as client_admin, TestClient(app) as client_user:
        r_a = client_admin.post(
            "/api/v1/auth/login",
            json={"email": admin_email, "password": pw, "firm_identifier": "arbor-co"},
        )
        csrf_a = r_a.json()["data"]["csrf_token"]

        assert (
            client_user.post(
                "/api/v1/auth/login",
                json={"email": user_email, "password": pw, "firm_identifier": "arbor-co"},
            ).status_code
            == 200
        )

        # Admin terminates target user's firm sessions
        assert (
            client_admin.post(
                f"/api/v1/auth/users/{target_uid}/sessions/revoke",
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 200
        )
        assert client_user.get("/api/v1/auth/me").status_code == 401

        # User logs back in, then admin suspends user
        assert (
            client_user.post(
                "/api/v1/auth/login",
                json={"email": user_email, "password": pw, "firm_identifier": "arbor-co"},
            ).status_code
            == 200
        )
        assert (
            client_admin.post(
                f"/api/v1/auth/users/{target_uid}/suspend",
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 200
        )
        assert client_user.get("/api/v1/auth/me").status_code == 401
        assert (
            client_user.post(
                "/api/v1/auth/login",
                json={"email": user_email, "password": pw, "firm_identifier": "arbor-co"},
            ).status_code
            == 401
        )

        # Admin reactivates suspended user -> login succeeds again
        assert (
            client_admin.post(
                f"/api/v1/auth/users/{target_uid}/reactivate",
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 200
        )
        assert (
            client_user.post(
                "/api/v1/auth/login",
                json={"email": user_email, "password": pw, "firm_identifier": "arbor-co"},
            ).status_code
            == 200
        )

        # Admin permanently deactivates user -> cannot reactivate or log in
        assert (
            client_admin.post(
                f"/api/v1/auth/users/{target_uid}/deactivate",
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 200
        )
        assert client_user.get("/api/v1/auth/me").status_code == 401
        assert (
            client_admin.post(
                f"/api/v1/auth/users/{target_uid}/reactivate",
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 403
        )
