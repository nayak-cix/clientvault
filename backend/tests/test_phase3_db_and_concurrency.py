"""Phase 3 tests: Database RLS, security_events immutability, concurrency, and audit hash chain."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from app.db.session import tenant_session
from app.repositories.iam import SessionRepository
from app.security.tokens import generate_opaque_token, hash_token
from tests.conftest import ClusterUrls, SeededTenants
from tests.test_phase3_auth_and_sessions import _build_test_app, _create_verified_user


def test_security_events_immutable_and_rls_on_invitations_and_role_permissions(
    pg_cluster: ClusterUrls,
    app_session_factory,
    seeded_tenants: SeededTenants,
) -> None:
    # 1. Insert security event as clientvault_app (commit first so row persists)
    sec_id = uuid.uuid4()
    s = app_session_factory()
    try:
        with s.begin():
            s.execute(
                text(
                    """
                    INSERT INTO security_events (id, event_type, severity, correlation_id)
                    VALUES (:id, 'test.event', 'info', :corr)
                    """
                ),
                {"id": sec_id, "corr": uuid.uuid4()},
            )
    finally:
        s.close()

    # App role cannot UPDATE or DELETE security_events
    s_upd = app_session_factory()
    try:
        with pytest.raises(ProgrammingError):
            with s_upd.begin():
                s_upd.execute(
                    text("UPDATE security_events SET event_type = 'tampered' WHERE id = :id"),
                    {"id": sec_id},
                )
    finally:
        s_upd.close()

    # Superuser is also blocked by trg_security_events_immutable
    super_url = f"postgresql+psycopg://postgres@127.0.0.1:{pg_cluster.port}/{pg_cluster.db_name}"
    super_eng = create_engine(super_url, future=True)
    try:
        with pytest.raises(DBAPIError, match="append-only and immutable"):
            with super_eng.begin() as conn:
                conn.execute(
                    text("DELETE FROM security_events WHERE id = :id"),
                    {"id": sec_id},
                )
    finally:
        super_eng.dispose()

    # 2. role_permissions FORCE RLS blocks runtime writes to system roles
    system_preparer_role = uuid.UUID("10000000-0000-4000-8000-000000000004")
    with pytest.raises(ProgrammingError):
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
            perm_id = ts.execute(
                text("SELECT id FROM permissions WHERE code = 'users:manage'")
            ).scalar_one()
            ts.execute(
                text(
                    "INSERT INTO role_permissions (role_id, permission_id) VALUES (:r, :p)"
                ),
                {"r": system_preparer_role, "p": perm_id},
            )

    # 3. firm_invitations FORCE RLS hides Firm A invitations when queried without Firm A context
    inv_id = uuid.uuid4()
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
        ts.execute(
            text(
                """
                INSERT INTO firm_invitations
                  (id, firm_id, email, role_id, invited_by_membership_id, token_hash, expires_at)
                VALUES
                  (:id, :f, 'rls-inv@arbor.example', :r, :m, :th, timezone('UTC', now()) + interval '1 day')
                """
            ),
            {
                "id": inv_id,
                "f": seeded_tenants.firm_a_id,
                "r": system_preparer_role,
                "m": seeded_tenants.admin_membership_a_id,
                "th": "f" * 64,
            },
        )
    with tenant_session(app_session_factory, seeded_tenants.firm_b_id) as ts_b:
        count_b = ts_b.execute(
            text("SELECT count(*) FROM firm_invitations WHERE id = :id"),
            {"id": inv_id},
        ).scalar_one()
        assert count_b == 0


def test_concurrent_session_revocation_is_atomic(
    app_session_factory,
    seeded_tenants: SeededTenants,
) -> None:
    from datetime import datetime, timedelta, timezone

    email = f"conc-{uuid.uuid4()}@arbor.example"
    uid, _ = _create_verified_user(
        app_session_factory, email=email, password="Concurrent-Password-2026!"
    )

    now = datetime.now(timezone.utc)
    s = app_session_factory()
    try:
        with s.begin():
            sess = SessionRepository.create_session(
                s,
                user_id=uid,
                token_hash=hash_token(generate_opaque_token(32)),
                csrf_token_hash=hash_token(generate_opaque_token(32)),
                active_firm_id=None,
                active_membership_id=None,
                mfa_verified=False,
                mfa_pending=False,
                ip_hash=None,
                user_agent="pytest",
                remember_me=False,
                idle_expires_at=now + timedelta(minutes=30),
                absolute_expires_at=now + timedelta(hours=12),
            )
            target_sid = sess.id
    finally:
        s.close()

    def _revoke_once() -> bool:
        db = app_session_factory()
        try:
            with db.begin():
                return SessionRepository.revoke_session_by_id(
                    db, session_id=target_sid, user_id=uid, reason="race_test"
                )
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = [fut.result() for fut in [pool.submit(_revoke_once) for _ in range(8)]]

    assert results.count(True) == 1
    assert results.count(False) == 7


def test_audit_event_hash_chain_consistency(
    pg_cluster: ClusterUrls,
    app_engine,
    app_session_factory,
    seeded_tenants: SeededTenants,
) -> None:
    admin_role = uuid.UUID("10000000-0000-4000-8000-000000000001")
    email = f"auditchain-{uuid.uuid4()}@arbor.example"
    pw = "Audit-Chain-Password-2026!"
    uid, _ = _create_verified_user(
        app_session_factory,
        email=email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=admin_role,
    )

    app, _, _ = _build_test_app(pg_cluster, app_engine)
    with TestClient(app) as client:
        r1 = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": pw, "firm_identifier": "arbor-co"},
        )
        csrf = r1.json()["data"]["csrf_token"]
        client.post(
            "/api/v1/auth/password/change",
            json={"current_password": pw, "new_password": "Audit-Chain-Password-2027!"},
            headers={"X-CSRF-Token": csrf},
        )

    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as ts:
        events = ts.execute(
            text(
                """
                SELECT action, prev_event_hash, event_hash, new_state_ref::text
                FROM audit_events
                WHERE firm_id = :f AND actor_user_id = :u
                ORDER BY occurred_at ASC, id ASC
                """
            ),
            {"f": seeded_tenants.firm_a_id, "u": uid},
        ).all()
        assert len(events) >= 2
        actions = [row[0] for row in events]
        assert "auth.login" in actions
        assert "auth.password_changed" in actions
        # Verify hash chaining and absence of raw passwords
        for idx in range(1, len(events)):
            assert events[idx][1] == events[idx - 1][2]
            assert pw not in (events[idx][3] or "")
