"""Distributed (atomic Redis Lua) and local sliding-window rate limiting."""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from threading import Lock
from typing import Protocol

from redis.exceptions import RedisError

from app.core.exceptions import ServiceUnavailableError
from app.integrations.redis_client import RedisManager

logger = logging.getLogger("clientvault.rate_limit")

# Atomic increment + conditional/self-healing TTL script.
# Guarantees expiry is set on first increment and prevents unbounded persistent keys.
_ATOMIC_RATE_LIMIT_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
else
    local ttl = redis.call('TTL', KEYS[1])
    if ttl < 0 then
        redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
    end
end
local ttl = redis.call('TTL', KEYS[1])
return {current, ttl}
"""


@dataclass(frozen=True)
class RateLimitDecision:
    """Result of evaluating a rate-limit bucket."""

    allowed: bool
    remaining: int
    retry_after_seconds: int


class RateLimiter(Protocol):
    """Rate limiter abstraction for authentication, MFA, and password reset."""

    def check_and_consume(
        self,
        *,
        bucket: str,
        limit: int,
        window_seconds: int,
    ) -> RateLimitDecision: ...

    def reset(self, *, bucket: str) -> None: ...


class InMemoryRateLimiter:
    """Thread-safe sliding-window rate limiter for single-process dev/test use."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def check_and_consume(
        self,
        *,
        bucket: str,
        limit: int,
        window_seconds: int,
    ) -> RateLimitDecision:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            q = self._events[bucket]
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                retry_after = max(1, int((q[0] + window_seconds) - now) + 1)
                return RateLimitDecision(
                    allowed=False, remaining=0, retry_after_seconds=retry_after
                )
            q.append(now)
            return RateLimitDecision(
                allowed=True,
                remaining=max(0, limit - len(q)),
                retry_after_seconds=0,
            )

    def reset(self, *, bucket: str) -> None:
        with self._lock:
            self._events.pop(bucket, None)


class HybridRateLimiter:
    """Uses atomic Redis Lua rate limiting when configured; never silently bypasses in prod."""

    def __init__(
        self,
        *,
        redis_manager: RedisManager,
        env: str,
        require_redis_in_prod: bool = True,
    ) -> None:
        self._redis_manager = redis_manager
        self._env = env
        self._require_redis_in_prod = require_redis_in_prod
        self._memory = InMemoryRateLimiter()

    def _redis_key(self, bucket: str) -> str:
        return f"cv:v1:rl:{bucket}"

    def _must_fail_closed(self) -> bool:
        if self._redis_manager.required:
            return True
        return self._env in ("staging", "production") and self._require_redis_in_prod

    def check_and_consume(
        self,
        *,
        bucket: str,
        limit: int,
        window_seconds: int,
    ) -> RateLimitDecision:
        if limit < 1 or window_seconds < 1:
            raise ValueError("limit and window_seconds must be >= 1")

        if self._redis_manager.is_configured:
            client = self._redis_manager.client
            if client is None:
                try:
                    self._redis_manager.connect()
                except (RedisError, OSError, TimeoutError) as exc:
                    logger.error(
                        "Redis rate limiter connect failed (%s); env=%s",
                        type(exc).__name__,
                        self._env,
                    )
                    if self._must_fail_closed():
                        raise ServiceUnavailableError(
                            "Authentication rate limiting service is temporarily unavailable"
                        ) from exc
                client = self._redis_manager.client

            if client is not None:
                try:
                    key = self._redis_key(bucket)
                    eval_fn = getattr(client, "eval", None)
                    if not callable(eval_fn):
                        raise RedisError("Redis client does not support atomic Lua eval")
                    raw_res = eval_fn(_ATOMIC_RATE_LIMIT_LUA, 1, key, window_seconds)
                    count = int(raw_res[0])
                    ttl = int(raw_res[1])
                    if count > limit:
                        return RateLimitDecision(
                            allowed=False,
                            remaining=0,
                            retry_after_seconds=max(1, ttl if ttl > 0 else window_seconds),
                        )
                    return RateLimitDecision(
                        allowed=True,
                        remaining=max(0, limit - count),
                        retry_after_seconds=0,
                    )
                except (RedisError, OSError, TimeoutError, ValueError, TypeError, IndexError) as exc:
                    logger.error(
                        "Redis atomic rate limiter failed (%s); env=%s",
                        type(exc).__name__,
                        self._env,
                    )
                    if self._must_fail_closed():
                        raise ServiceUnavailableError(
                            "Authentication rate limiting service is temporarily unavailable"
                        ) from exc

        if self._must_fail_closed():
            raise ServiceUnavailableError(
                "Distributed Redis rate limiting is required in staging/production"
            )

        return self._memory.check_and_consume(
            bucket=bucket, limit=limit, window_seconds=window_seconds
        )

    def reset(self, *, bucket: str) -> None:
        if self._redis_manager.client is not None:
            try:
                self._redis_manager.client.delete(self._redis_key(bucket))
            except (RedisError, OSError, TimeoutError):
                logger.warning("Failed to reset Redis rate limit key")
        self._memory.reset(bucket=bucket)
