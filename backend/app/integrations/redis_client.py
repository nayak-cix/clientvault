"""Redis connection lifecycle, health probing, and typed non-sensitive cache."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

import redis
from pydantic import BaseModel
from redis.exceptions import RedisError

from app.core.exceptions import PolicyViolationError, ServiceUnavailableError, ValidationError

logger = logging.getLogger("clientvault.redis")

TModel = TypeVar("TModel", bound=BaseModel)

_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9:._-]{1,128}$")
_FORBIDDEN_CACHE_TERMS = (
    "password",
    "passwd",
    "secret",
    "token",
    "auth",
    "jwt",
    "session",
    "private_key",
    "encryption_key",
    "api_key",
    "credential",
    "document_blob",
    "ledger_payload",
)


@dataclass(frozen=True)
class RedisHealthStatus:
    """Sanitized Redis connectivity check result."""

    configured: bool
    required: bool
    status: str  # "healthy" | "unhealthy" | "disabled"
    detail: str


class RedisClientProtocol(Protocol):
    """Minimal subset of synchronous redis.Redis operations used by Phase 2."""

    def ping(self) -> bool: ...
    def get(self, name: str) -> str | bytes | None: ...
    def setex(self, name: str, time: int, value: str | bytes) -> bool: ...
    def delete(self, *names: str) -> int: ...
    def scan_iter(self, match: str | None = None, count: int | None = None) -> Any: ...
    def close(self) -> None: ...


class RedisManager:
    """Manages optional Redis connection pool lifecycle and health checks."""

    def __init__(
        self,
        *,
        redis_url: str | None,
        required: bool = False,
        socket_timeout_seconds: float = 2.0,
        connect_timeout_seconds: float = 2.0,
        client_override: RedisClientProtocol | None = None,
    ) -> None:
        self._redis_url = redis_url
        self.required = required
        self._socket_timeout = socket_timeout_seconds
        self._connect_timeout = connect_timeout_seconds
        self._pool: redis.ConnectionPool | None = None
        self._client: RedisClientProtocol | None = client_override

    @property
    def is_configured(self) -> bool:
        return self._redis_url is not None or self._client is not None

    @property
    def client(self) -> RedisClientProtocol | None:
        return self._client

    def connect(self) -> None:
        """Initialize Redis connection pool if configured."""
        if self._client is not None or self._redis_url is None:
            return
        self._pool = redis.ConnectionPool.from_url(
            self._redis_url,
            decode_responses=True,
            socket_timeout=self._socket_timeout,
            socket_connect_timeout=self._connect_timeout,
            health_check_interval=30,
        )
        self._client = redis.Redis(connection_pool=self._pool)

    def close(self) -> None:
        """Close active Redis client and pool cleanly during shutdown."""
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                logger.warning("Ignored error while closing Redis client")
            finally:
                self._client = None
        if self._pool is not None:
            try:
                self._pool.disconnect()
            except Exception:
                logger.warning("Ignored error while disconnecting Redis pool")
            finally:
                self._pool = None

    def check_health(self) -> RedisHealthStatus:
        """Probe Redis connectivity without leaking connection URLs or credentials."""
        if not self.is_configured:
            if self.required:
                return RedisHealthStatus(
                    configured=False,
                    required=True,
                    status="unhealthy",
                    detail="Redis is required but not configured",
                )
            return RedisHealthStatus(
                configured=False,
                required=False,
                status="disabled",
                detail="Redis is not configured (optional)",
            )

        if self._client is None:
            self.connect()

        if self._client is None:
            return RedisHealthStatus(
                configured=True,
                required=self.required,
                status="unhealthy",
                detail="Redis client unavailable",
            )

        try:
            ok = bool(self._client.ping())
            return RedisHealthStatus(
                configured=True,
                required=self.required,
                status="healthy" if ok else "unhealthy",
                detail="PING succeeded" if ok else "PING returned falsy",
            )
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Redis health check failed: %s", type(exc).__name__)
            return RedisHealthStatus(
                configured=True,
                required=self.required,
                status="unhealthy",
                detail=f"Redis connectivity error ({type(exc).__name__})",
            )


class TypedCache:
    """Typed, TTL-enforced JSON cache prohibiting sensitive secrets/tokens/documents."""

    KEY_PREFIX = "cv:v1"
    MAX_TTL_SECONDS = 86_400

    def __init__(
        self,
        manager: RedisManager,
        *,
        default_ttl_seconds: int = 300,
    ) -> None:
        if default_ttl_seconds < 1 or default_ttl_seconds > self.MAX_TTL_SECONDS:
            raise ValidationError("default_ttl_seconds must be between 1 and 86400")
        self._manager = manager
        self._default_ttl = default_ttl_seconds

    @classmethod
    def build_key(cls, namespace: str, key: str) -> str:
        """Build a validated namespaced key and block sensitive cache categories."""
        ns = namespace.strip()
        item = key.strip()
        if not _SAFE_SEGMENT_RE.fullmatch(ns) or not _SAFE_SEGMENT_RE.fullmatch(item):
            raise ValidationError("Cache namespace and key must match safe ASCII characters")
        combined = f"{ns}:{item}".lower()
        if any(term in combined for term in _FORBIDDEN_CACHE_TERMS):
            raise PolicyViolationError(
                "Sensitive credentials, tokens, keys, or documents must not be stored in cache"
            )
        return f"{cls.KEY_PREFIX}:{ns}:{item}"

    def _get_client_or_handle_unavailable(self) -> RedisClientProtocol | None:
        client = self._manager.client
        if client is None and self._manager.is_configured:
            self._manager.connect()
            client = self._manager.client
        if client is None and self._manager.required:
            raise ServiceUnavailableError("Required Redis cache is unavailable")
        return client

    def get_model(
        self, namespace: str, key: str, model_cls: type[TModel]
    ) -> TModel | None:
        """Fetch and validate a Pydantic model from cache; fail-safe on optional Redis."""
        full_key = self.build_key(namespace, key)
        client = self._get_client_or_handle_unavailable()
        if client is None:
            return None
        try:
            raw = client.get(full_key)
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Cache read failed (%s)", type(exc).__name__)
            if self._manager.required:
                raise ServiceUnavailableError("Redis cache read failed") from exc
            return None

        if raw is None:
            return None
        payload = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        return model_cls.model_validate_json(payload)

    def set_model(
        self,
        namespace: str,
        key: str,
        value: BaseModel,
        *,
        ttl_seconds: int | None = None,
    ) -> bool:
        """Serialize a Pydantic model via JSON with explicit bounded TTL."""
        ttl = self._default_ttl if ttl_seconds is None else ttl_seconds
        if ttl < 1 or ttl > self.MAX_TTL_SECONDS:
            raise ValidationError("ttl_seconds must be between 1 and 86400")

        full_key = self.build_key(namespace, key)
        client = self._get_client_or_handle_unavailable()
        if client is None:
            return False

        serialized = value.model_dump_json()
        try:
            return bool(client.setex(full_key, ttl, serialized))
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Cache write failed (%s)", type(exc).__name__)
            if self._manager.required:
                raise ServiceUnavailableError("Redis cache write failed") from exc
            return False

    def delete(self, namespace: str, key: str) -> int:
        """Delete a single cache entry safely."""
        full_key = self.build_key(namespace, key)
        client = self._get_client_or_handle_unavailable()
        if client is None:
            return 0
        try:
            return int(client.delete(full_key))
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Cache delete failed (%s)", type(exc).__name__)
            if self._manager.required:
                raise ServiceUnavailableError("Redis cache delete failed") from exc
            return 0

    def invalidate_namespace(self, namespace: str, *, batch_size: int = 100) -> int:
        """Invalidate keys in a namespace using incremental SCAN (never KEYS *)."""
        ns = namespace.strip()
        if not _SAFE_SEGMENT_RE.fullmatch(ns):
            raise ValidationError("Invalid cache namespace")
        if any(term in ns.lower() for term in _FORBIDDEN_CACHE_TERMS):
            raise PolicyViolationError("Forbidden cache namespace")

        client = self._get_client_or_handle_unavailable()
        if client is None:
            return 0

        pattern = f"{self.KEY_PREFIX}:{ns}:*"
        deleted = 0
        batch: list[str] = []
        try:
            for matched_key in client.scan_iter(match=pattern, count=batch_size):
                key_str = (
                    matched_key.decode("utf-8")
                    if isinstance(matched_key, bytes)
                    else str(matched_key)
                )
                batch.append(key_str)
                if len(batch) >= batch_size:
                    deleted += int(client.delete(*batch))
                    batch.clear()
            if batch:
                deleted += int(client.delete(*batch))
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning("Cache namespace invalidation failed (%s)", type(exc).__name__)
            if self._manager.required:
                raise ServiceUnavailableError("Redis cache invalidation failed") from exc
            return deleted
        return deleted
