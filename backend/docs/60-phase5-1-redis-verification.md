# ClientVault Phase 5.1 — Redis Integration Verification

## Architectural Role Assessment

Phase 5 AI document intelligence and background job orchestration run **authoritatively on PostgreSQL 15** (`background_jobs`, `idempotency_records`, `user_sessions`), so **Redis is not required** for Phase 5 job execution, OCR, extraction, provenance, review, or core business APIs.

Redis (`RedisManager`, `TypedCache`, `HybridRateLimiter`) is retained exclusively as an optional cache and multi-worker production distributed rate-limiting backend.

## Verified Outage & Failure Behavior (`test_failure_recovery_redis_outage_dead_letter_and_pool_recovery`)

- **Host Status**: `redis-server` and `redis-cli` are **NOT INSTALLED** (`REDIS:UNAVAILABLE`).
- **When `redis_required=False` (Development / Single-Instance)**: `RedisManager(redis_url="redis://127.0.0.1:6399/0", required=False).check_health()` returns `status='unhealthy'`, `required=False`, leaving `/api/v1/health/ready` ready when PostgreSQL is healthy and keeping all Phase 4–5 APIs and `BackgroundJobDispatcher` operational.
- **When `redis_required=True` or `env='production'`**:
  - `check_health()` returns `status='unhealthy'`, `required=True` and direct `ping()` raises `redis.exceptions.RedisError`.
  - `HybridRateLimiter(..., env="production", require_redis_in_prod=True).check_and_consume()` fails closed by raising `ServiceUnavailableError` (`503`) rather than silently falling back to insecure per-process memory limits.
