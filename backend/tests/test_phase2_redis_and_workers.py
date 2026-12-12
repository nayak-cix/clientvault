"""Phase 2 tests: Redis lifecycle, typed cache guardrails, retry policy, and idempotent jobs."""

from __future__ import annotations

import fnmatch
import uuid

import pytest
from pydantic import BaseModel
from redis.exceptions import ConnectionError as RedisConnectionError

from app.core.exceptions import PolicyViolationError, ServiceUnavailableError, ValidationError
from app.db.models.governance import BackgroundJob
from app.integrations.redis_client import RedisManager, TypedCache
from app.workers.jobs import BackgroundJobDispatcher
from app.workers.retry import RetryPolicy
from tests.conftest import SeededTenants


class _SampleCachedMeta(BaseModel):
    firm_code: str
    count: int


class _FakeRedisClient:
    """In-memory deterministic Redis test double implementing RedisClientProtocol."""

    def __init__(self, *, fail: bool = False) -> None:
        self.store: dict[str, tuple[int, str]] = {}
        self.fail = fail
        self.closed = False

    def ping(self) -> bool:
        if self.fail:
            raise RedisConnectionError("Simulated Redis outage")
        return True

    def get(self, name: str) -> str | None:
        if self.fail:
            raise RedisConnectionError("Simulated Redis outage")
        entry = self.store.get(name)
        return entry[1] if entry is not None else None

    def setex(self, name: str, time: int, value: str | bytes) -> bool:
        if self.fail:
            raise RedisConnectionError("Simulated Redis outage")
        text_val = value.decode("utf-8") if isinstance(value, bytes) else value
        self.store[name] = (time, text_val)
        return True

    def delete(self, *names: str) -> int:
        if self.fail:
            raise RedisConnectionError("Simulated Redis outage")
        removed = 0
        for name in names:
            if name in self.store:
                del self.store[name]
                removed += 1
        return removed

    def scan_iter(self, match: str | None = None, count: int | None = None):
        if self.fail:
            raise RedisConnectionError("Simulated Redis outage")
        pattern = match or "*"
        for key in list(self.store.keys()):
            if fnmatch.fnmatch(key, pattern):
                yield key

    def close(self) -> None:
        self.closed = True


def test_redis_manager_lifecycle_health_and_failure_modes() -> None:
    disabled_mgr = RedisManager(redis_url=None, required=False)
    disabled_status = disabled_mgr.check_health()
    assert disabled_status.status == "disabled"
    assert disabled_status.required is False

    req_missing_mgr = RedisManager(redis_url=None, required=True)
    assert req_missing_mgr.check_health().status == "unhealthy"

    fake_ok = _FakeRedisClient()
    healthy_mgr = RedisManager(redis_url=None, required=True, client_override=fake_ok)
    assert healthy_mgr.check_health().status == "healthy"
    healthy_mgr.close()
    assert fake_ok.closed is True

    fake_down = _FakeRedisClient(fail=True)
    failing_mgr = RedisManager(redis_url=None, required=True, client_override=fake_down)
    down_status = failing_mgr.check_health()
    assert down_status.status == "unhealthy"
    assert "ConnectionError" in down_status.detail


def test_typed_cache_ttl_invalidation_and_secret_guardrails() -> None:
    fake = _FakeRedisClient()
    mgr = RedisManager(redis_url=None, required=False, client_override=fake)
    cache = TypedCache(mgr, default_ttl_seconds=120)

    # Sensitive terms prohibited in cache keys/namespaces
    for bad_ns, bad_key in [
        ("auth_tokens", "user-1"),
        ("users", "password_reset"),
        ("kms", "encryption_key_v1"),
        ("docs", "document_blob_123"),
    ]:
        with pytest.raises(PolicyViolationError):
            cache.set_model(bad_ns, bad_key, _SampleCachedMeta(firm_code="x", count=1))

    # Invalid TTL rejected
    with pytest.raises(ValidationError):
        cache.set_model("meta", "firm_a", _SampleCachedMeta(firm_code="a", count=1), ttl_seconds=0)

    # Valid typed roundtrip and namespace invalidation
    model = _SampleCachedMeta(firm_code="arbor-co", count=4)
    assert cache.set_model("firm_meta", "arbor", model, ttl_seconds=60) is True
    assert cache.set_model("firm_meta", "beacon", model, ttl_seconds=60) is True
    assert cache.set_model("other_ns", "keep", model, ttl_seconds=60) is True

    fetched = cache.get_model("firm_meta", "arbor", _SampleCachedMeta)
    assert fetched == model

    removed = cache.invalidate_namespace("firm_meta")
    assert removed == 2
    assert cache.get_model("firm_meta", "arbor", _SampleCachedMeta) is None
    assert cache.get_model("other_ns", "keep", _SampleCachedMeta) == model

    # Optional Redis outage fails open to cache miss; required Redis raises 503 error
    fake.fail = True
    assert cache.get_model("other_ns", "keep", _SampleCachedMeta) is None

    req_mgr = RedisManager(redis_url=None, required=True, client_override=fake)
    req_cache = TypedCache(req_mgr, default_ttl_seconds=120)
    with pytest.raises(ServiceUnavailableError):
        req_cache.get_model("other_ns", "keep", _SampleCachedMeta)


def test_background_job_idempotency_retry_and_dead_letter(
    app_session_factory, seeded_tenants: SeededTenants
) -> None:
    policy = RetryPolicy(max_attempts=2, base_backoff_seconds=2.0, max_backoff_seconds=10.0)
    assert policy.delay_for_attempt(1) == 2.0
    assert policy.delay_for_attempt(2) == 4.0

    dispatcher = BackgroundJobDispatcher(app_session_factory, retry_policy=policy)
    idem_key = f"job-{uuid.uuid4()}"

    job1, created1 = dispatcher.enqueue(
        firm_id=seeded_tenants.firm_a_id,
        job_type="system_health_probe",
        idempotency_key=idem_key,
        payload_metadata={"note": "phase2-test"},
        max_attempts=2,
    )
    assert created1 is True

    # Duplicate enqueue returns identical job idempotently
    job2, created2 = dispatcher.enqueue(
        firm_id=seeded_tenants.firm_a_id,
        job_type="system_health_probe",
        idempotency_key=idem_key,
    )
    assert created2 is False
    assert job2.id == job1.id

    class _FailingHandler:
        job_type = "system_health_probe"

        def handle(self, job: BackgroundJob, session) -> None:
            raise RuntimeError("Transient error with secret=topsecret123")

    # Attempt 1 -> failed + retry delay
    res1 = dispatcher.execute(
        firm_id=seeded_tenants.firm_a_id,
        job_id=job1.id,
        handler=_FailingHandler(),
    )
    assert res1.status == "failed"
    assert res1.attempt_count == 1
    assert res1.next_retry_delay_seconds == 2.0
    assert res1.error_summary is not None
    assert "topsecret123" not in res1.error_summary
    assert "[REDACTED]" in res1.error_summary

    # Attempt 2 -> dead_letter
    res2 = dispatcher.execute(
        firm_id=seeded_tenants.firm_a_id,
        job_id=job1.id,
        handler=_FailingHandler(),
    )
    assert res2.status == "dead_letter"
    assert res2.attempt_count == 2
    assert res2.next_retry_delay_seconds is None

    # Succeeding job replays idempotently on second execute
    class _SuccessHandler:
        job_type = "system_health_probe"

        def handle(self, job: BackgroundJob, session) -> None:
            return None

    ok_job, _ = dispatcher.enqueue(
        firm_id=seeded_tenants.firm_a_id,
        job_type="system_health_probe",
        idempotency_key=f"ok-{uuid.uuid4()}",
    )
    ok_res1 = dispatcher.execute(
        firm_id=seeded_tenants.firm_a_id,
        job_id=ok_job.id,
        handler=_SuccessHandler(),
    )
    assert ok_res1.status == "succeeded"
    assert ok_res1.idempotent_replay is False

    ok_res2 = dispatcher.execute(
        firm_id=seeded_tenants.firm_a_id,
        job_id=ok_job.id,
        handler=_SuccessHandler(),
    )
    assert ok_res2.status == "succeeded"
    assert ok_res2.idempotent_replay is True
