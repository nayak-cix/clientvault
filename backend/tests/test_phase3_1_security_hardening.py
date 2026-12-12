"""Phase 3.1 tests: Atomic Redis Lua rate limiting, MFA enroll limits, trusted proxies, session expiry."""

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Lock

import pyotp
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import text
from starlette.requests import Request

from app.core.config import AppSettings
from app.core.exceptions import ServiceUnavailableError
from app.integrations.redis_client import RedisManager
from app.main import create_app
from app.security.network import extract_client_ip, parse_trusted_proxy_cidrs
from app.security.notifications import InMemoryEmailProvider
from app.security.rate_limit import HybridRateLimiter
from tests.conftest import ClusterUrls, SeededTenants
from tests.test_phase3_auth_and_sessions import _create_verified_user


class _LuaFakeRedis:
    """Thread-safe test double executing atomic INCR+EXPIRE+TTL semantics for Lua eval."""

    def __init__(self, *, fail: bool = False) -> None:
        self._lock = Lock()
        self._data: dict[str, tuple[int, float | None]] = {}
        self.fail = fail
        self.eval_calls = 0

    def ping(self) -> bool:
        if self.fail:
            raise RedisConnectionError("Simulated Redis outage")
        return True

    def eval(self, script: str, numkeys: int, *keys_and_args):
        assert numkeys == 1
        assert "INCR" in script and "EXPIRE" in script and "TTL" in script
        if self.fail:
            raise RedisConnectionError("Simulated Redis outage")

        key = str(keys_and_args[0])
        window_seconds = int(keys_and_args[1])
        now = time.monotonic()

        with self._lock:
            self.eval_calls += 1
            entry = self._data.get(key)
            if entry is not None and entry[1] is not None and entry[1] <= now:
                entry = None

            if entry is None:
                count = 1
                expires_at: float | None = now + window_seconds
            else:
                count = entry[0] + 1
                expires_at = entry[1]
                if expires_at is None:
                    expires_at = now + window_seconds

            self._data[key] = (count, expires_at)
            ttl = max(1, int(expires_at - now)) if expires_at is not None else -1
            return [count, ttl]

    def inject_unbounded_key(self, key: str, count: int) -> None:
        with self._lock:
            self._data[key] = (count, None)

    def get_expires_at(self, key: str) -> float | None:
        with self._lock:
            entry = self._data.get(key)
            return entry[1] if entry is not None else None

    def delete(self, *names: str) -> int:
        with self._lock:
            removed = 0
            for name in names:
                if name in self._data:
                    del self._data[name]
                    removed += 1
            return removed

    def close(self) -> None:
        return None


def test_atomic_redis_lua_rate_limiter_expiry_concurrency_and_failure_policy() -> None:
    fake = _LuaFakeRedis()
    mgr = RedisManager(redis_url=None, required=True, client_override=fake)
    limiter = HybridRateLimiter(redis_manager=mgr, env="production", require_redis_in_prod=True)

    # 1. First increment establishes expiry; subsequent increments preserve window
    d1 = limiter.check_and_consume(bucket="login:ip:a", limit=5, window_seconds=120)
    assert d1.allowed is True
    assert d1.remaining == 4
    first_exp = fake.get_expires_at("cv:v1:rl:login:ip:a")
    assert first_exp is not None

    time.sleep(0.02)
    d2 = limiter.check_and_consume(bucket="login:ip:a", limit=5, window_seconds=120)
    assert d2.allowed is True
    assert d2.remaining == 3
    assert fake.get_expires_at("cv:v1:rl:login:ip:a") == first_exp

    # 2. Unbounded key lacking TTL is self-healed by Lua script
    fake.inject_unbounded_key("cv:v1:rl:legacy", 1)
    assert fake.get_expires_at("cv:v1:rl:legacy") is None
    limiter.check_and_consume(bucket="legacy", limit=5, window_seconds=60)
    assert fake.get_expires_at("cv:v1:rl:legacy") is not None

    # 3. Concurrent requests cannot bypass limit
    with ThreadPoolExecutor(max_workers=8) as pool:
        decisions = [
            fut.result()
            for fut in [
                pool.submit(
                    limiter.check_and_consume,
                    bucket="conc:bucket",
                    limit=5,
                    window_seconds=60,
                )
                for _ in range(20)
            ]
        ]
    assert sum(1 for d in decisions if d.allowed) == 5
    assert sum(1 for d in decisions if not d.allowed) == 15

    # 4. Production/required Redis failure fails closed (never silently bypassed)
    fake.fail = True
    with pytest.raises(ServiceUnavailableError):
        limiter.check_and_consume(bucket="login:ip:a", limit=5, window_seconds=60)

    # 5. Optional dev Redis failure degrades safely to in-memory limiter
    dev_mgr = RedisManager(redis_url=None, required=False, client_override=fake)
    dev_limiter = HybridRateLimiter(
        redis_manager=dev_mgr, env="development", require_redis_in_prod=True
    )
    dev_d = dev_limiter.check_and_consume(bucket="dev:bucket", limit=2, window_seconds=60)
    assert dev_d.allowed is True


def test_mfa_enrollment_rate_limiting_and_aggregate_quota(
    pg_cluster: ClusterUrls,
    app_engine,
    app_session_factory,
    seeded_tenants: SeededTenants,
) -> None:
    admin_role = uuid.UUID("10000000-0000-4000-8000-000000000001")
    abuser_email = f"enroll-abuse-{uuid.uuid4()}@arbor.example"
    legit_email = f"enroll-legit-{uuid.uuid4()}@arbor.example"
    agg_email = f"enroll-agg-{uuid.uuid4()}@arbor.example"
    pw = "Mfa-Enroll-Limit-Passphrase-2026!"

    _create_verified_user(
        app_session_factory,
        email=abuser_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=admin_role,
    )
    _create_verified_user(
        app_session_factory,
        email=legit_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=admin_role,
    )
    _create_verified_user(
        app_session_factory,
        email=agg_email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=admin_role,
    )

    settings = AppSettings(
        env="test",
        database_url=pg_cluster.app_url,
        mfa_encryption_key="test-phase31-mfa-encryption-key-material",
        mfa_enroll_init_max_attempts_per_window=3,
        mfa_max_attempts_per_window=3,
        mfa_aggregate_max_attempts_per_window=4,
        argon2_time_cost=1,
        argon2_memory_cost_kib=16384,
        argon2_parallelism=1,
    )
    app = create_app(
        settings=settings,
        engine_override=app_engine,
        email_provider_override=InMemoryEmailProvider(),
    )

    with TestClient(app) as client_abuser, TestClient(app) as client_legit, TestClient(app) as client_agg:
        r_ab = client_abuser.post(
            "/api/v1/auth/login",
            json={"email": abuser_email, "password": pw, "firm_identifier": "arbor-co"},
        )
        csrf_ab = r_ab.json()["data"]["csrf_token"]

        # 1. Repeated /mfa/enroll regenerations hit rate limit on 4th attempt
        for _ in range(3):
            assert (
                client_abuser.post(
                    "/api/v1/auth/mfa/enroll", headers={"X-CSRF-Token": csrf_ab}
                ).status_code
                == 200
            )
        r_429 = client_abuser.post(
            "/api/v1/auth/mfa/enroll", headers={"X-CSRF-Token": csrf_ab}
        )
        assert r_429.status_code == 429
        assert "Retry-After" in r_429.headers

        # 2. Separate user is unaffected and completes legitimate enrollment cleanly
        r_lg = client_legit.post(
            "/api/v1/auth/login",
            json={"email": legit_email, "password": pw, "firm_identifier": "arbor-co"},
        )
        csrf_lg = r_lg.json()["data"]["csrf_token"]
        secret = client_legit.post(
            "/api/v1/auth/mfa/enroll", headers={"X-CSRF-Token": csrf_lg}
        ).json()["data"]["shared_secret"]
        r_conf = client_legit.post(
            "/api/v1/auth/mfa/enroll/confirm",
            json={"code": pyotp.TOTP(secret).now()},
            headers={"X-CSRF-Token": csrf_lg},
        )
        assert r_conf.status_code == 200
        assert r_conf.json()["data"]["mfa_enabled"] is True

        # 3. Switching endpoints (enroll -> enroll/confirm failures) cannot bypass aggregate limit (4)
        r_ag = client_agg.post(
            "/api/v1/auth/login",
            json={"email": agg_email, "password": pw, "firm_identifier": "arbor-co"},
        )
        csrf_ag = r_ag.json()["data"]["csrf_token"]
        assert (
            client_agg.post(
                "/api/v1/auth/mfa/enroll", headers={"X-CSRF-Token": csrf_ag}
            ).status_code
            == 200
        )  # aggregate=1
        assert (
            client_agg.post(
                "/api/v1/auth/mfa/enroll", headers={"X-CSRF-Token": csrf_ag}
            ).status_code
            == 200
        )  # aggregate=2
        assert (
            client_agg.post(
                "/api/v1/auth/mfa/enroll/confirm",
                json={"code": "000000"},
                headers={"X-CSRF-Token": csrf_ag},
            ).status_code
            == 422
        )  # aggregate=3
        assert (
            client_agg.post(
                "/api/v1/auth/mfa/enroll/confirm",
                json={"code": "000000"},
                headers={"X-CSRF-Token": csrf_ag},
            ).status_code
            == 422
        )  # aggregate=4
        # 5th MFA operation (even back on /mfa/enroll where enroll_init=2 < 3) is blocked by aggregate=4!
        assert (
            client_agg.post(
                "/api/v1/auth/mfa/enroll", headers={"X-CSRF-Token": csrf_ag}
            ).status_code
            == 429
        )


def _make_request(peer_host: str | None, xff: str | None = None) -> Request:
    headers = []
    if xff is not None:
        headers.append((b"x-forwarded-for", xff.encode("latin-1")))
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/login",
        "headers": headers,
        "client": (peer_host, 12345) if peer_host is not None else None,
    }
    return Request(scope)


def test_trusted_proxy_ip_extraction_and_spoof_resistance(
    pg_cluster: ClusterUrls, app_engine
) -> None:
    # 1. Invalid CIDR rejected at config validation
    with pytest.raises(PydanticValidationError):
        AppSettings(env="development", trusted_proxy_cidrs=["not-a-cidr"])

    trusted = parse_trusted_proxy_cidrs(["10.0.0.0/8", "fc00::/7"])

    # 2. Direct connection (no trusted proxies) ignores X-Forwarded-For
    assert (
        extract_client_ip(_make_request("198.51.100.10", "203.0.113.99"), ())
        == "198.51.100.10"
    )

    # 3. Untrusted proxy peer ignores X-Forwarded-For
    assert (
        extract_client_ip(_make_request("198.51.100.10", "203.0.113.99"), trusted)
        == "198.51.100.10"
    )

    # 4. Trusted proxy with multi-hop chain extracts first untrusted hop from right & normalizes IPv6
    assert (
        extract_client_ip(
            _make_request("10.0.0.5", "192.0.2.1, 2001:0db8::0001, 10.0.0.9"),
            trusted,
        )
        == "2001:db8::1"
    )

    # 5. Malformed or spoofed X-Forwarded-For from trusted proxy falls back safely to peer IP
    assert (
        extract_client_ip(
            _make_request("10.0.0.5", "evil-spoof, 203.0.113.50"), trusted
        )
        == "10.0.0.5"
    )
    assert (
        extract_client_ip(
            _make_request("10.0.0.5", "203.0.113.50, "), trusted
        )
        == "10.0.0.5"
    )

    # 6. End-to-end HTTP test: spoofed X-Forwarded-For from untrusted peer cannot bypass IP login rate limit
    settings = AppSettings(
        env="test",
        database_url=pg_cluster.app_url,
        trusted_proxy_cidrs=["10.0.0.0/8"],
        login_max_attempts_per_ip=3,
        login_max_attempts_per_account=10,
        argon2_time_cost=1,
        argon2_memory_cost_kib=16384,
        argon2_parallelism=1,
    )
    app = create_app(settings=settings, engine_override=app_engine)
    with TestClient(app) as client:
        for idx in range(3):
            r = client.post(
                "/api/v1/auth/login",
                json={"email": f"u{idx}@arbor.example", "password": "Wrong-Password-1!"},
                headers={"X-Forwarded-For": f"203.0.113.{idx + 1}"},
            )
            assert r.status_code == 401
        # 4th attempt with a new spoofed X-Forwarded-For still hits the same IP limit -> 429
        r_blocked = client.post(
            "/api/v1/auth/login",
            json={"email": "u99@arbor.example", "password": "Wrong-Password-1!"},
            headers={"X-Forwarded-For": "203.0.113.99"},
        )
        assert r_blocked.status_code == 429


def test_session_absolute_idle_remember_me_and_boundary_expiry(
    pg_cluster: ClusterUrls,
    app_engine,
    app_session_factory,
    seeded_tenants: SeededTenants,
) -> None:
    partner_role = uuid.UUID("10000000-0000-4000-8000-000000000002")
    email = f"sess-exp-{uuid.uuid4()}@arbor.example"
    pw = "Session-Expiry-Passphrase-2026!"
    uid, _ = _create_verified_user(
        app_session_factory,
        email=email,
        password=pw,
        firm_id=seeded_tenants.firm_a_id,
        role_id=partner_role,
    )

    settings = AppSettings(
        env="test",
        database_url=pg_cluster.app_url,
        session_idle_timeout_minutes=15,
        session_absolute_timeout_hours=6,
        session_remember_absolute_hours=72,
        argon2_time_cost=1,
        argon2_memory_cost_kib=16384,
        argon2_parallelism=1,
    )
    app = create_app(settings=settings, engine_override=app_engine)

    with TestClient(app) as client_std, TestClient(app) as client_rem:
        # 1. Verify remember_me=False vs remember_me=True absolute TTLs
        r_std = client_std.post(
            "/api/v1/auth/login",
            json={"email": email, "password": pw, "remember_me": False},
        )
        r_rem = client_rem.post(
            "/api/v1/auth/login",
            json={"email": email, "password": pw, "remember_me": True},
        )
        assert r_std.status_code == 200 and r_rem.status_code == 200
        csrf_std = r_std.json()["data"]["csrf_token"]

        s = app_session_factory()
        try:
            with s.begin():
                rows = s.execute(
                    text(
                        """
                        SELECT id, remember_me, idle_expires_at, absolute_expires_at, created_at
                        FROM user_sessions
                        WHERE user_id = :u AND revoked_at IS NULL
                        """
                    ),
                    {"u": uid},
                ).all()
                by_rem = {row[1]: row for row in rows}
                std_id, _, std_idle, std_abs, std_created = by_rem[False]
                rem_id, _, rem_idle, rem_abs, rem_created = by_rem[True]

                assert timedelta(hours=5, minutes=59) <= (std_abs - std_created) <= timedelta(hours=6, minutes=1)
                assert timedelta(hours=71, minutes=59) <= (rem_abs - rem_created) <= timedelta(hours=72, minutes=1)
                assert timedelta(minutes=14) <= (std_idle - std_created) <= timedelta(minutes=15, seconds=5)
        finally:
            s.close()

        # 2. Sliding idle renewal + cap at absolute_expires_at during firm-context rotation
        s = app_session_factory()
        try:
            with s.begin():
                near_abs = datetime.now(timezone.utc) + timedelta(minutes=2)
                s.execute(
                    text(
                        "UPDATE user_sessions SET absolute_expires_at = :abs, idle_expires_at = :abs WHERE id = :sid"
                    ),
                    {"abs": near_abs, "sid": std_id},
                )
        finally:
            s.close()

        r_rot = client_std.post(
            "/api/v1/auth/firm-context",
            json={"firm_id": str(seeded_tenants.firm_a_id)},
            headers={"X-CSRF-Token": csrf_std},
        )
        assert r_rot.status_code == 200

        s = app_session_factory()
        try:
            with s.begin():
                new_idle, new_abs = s.execute(
                    text("SELECT idle_expires_at, absolute_expires_at FROM user_sessions WHERE id = :sid"),
                    {"sid": std_id},
                ).one()
                assert new_idle <= new_abs
        finally:
            s.close()

        # 3. Absolute expiry enforced even when idle_expires_at is still in the future
        s = app_session_factory()
        try:
            with s.begin():
                now = datetime.now(timezone.utc)
                s.execute(
                    text(
                        "UPDATE user_sessions SET absolute_expires_at = :past, idle_expires_at = :future WHERE id = :sid"
                    ),
                    {
                        "past": now - timedelta(seconds=1),
                        "future": now + timedelta(minutes=10),
                        "sid": std_id,
                    },
                )
        finally:
            s.close()

        assert client_std.get("/api/v1/auth/me").status_code == 401
        s = app_session_factory()
        try:
            with s.begin():
                reason = s.execute(
                    text("SELECT revocation_reason FROM user_sessions WHERE id = :sid"),
                    {"sid": std_id},
                ).scalar_one()
                assert reason == "expired"
        finally:
            s.close()

        # 4. Idle expiry enforced even when absolute_expires_at is still in the future
        s = app_session_factory()
        try:
            with s.begin():
                now = datetime.now(timezone.utc)
                s.execute(
                    text(
                        "UPDATE user_sessions SET idle_expires_at = :past, absolute_expires_at = :future WHERE id = :sid"
                    ),
                    {
                        "past": now - timedelta(seconds=1),
                        "future": now + timedelta(hours=24),
                        "sid": rem_id,
                    },
                )
        finally:
            s.close()

        assert client_rem.get("/api/v1/auth/me").status_code == 401
