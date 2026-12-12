"""Application liveness and dependency readiness orchestration service."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import AppSettings
from app.integrations.redis_client import RedisManager
from app.observability.metrics import ObservabilityRegistry
from app.repositories.base import SystemCatalogRepository
from app.schemas.health import DependencyStatus, LivenessResponse, ReadinessResponse

logger = logging.getLogger("clientvault.health")


class HealthService:
    """Computes sanitized liveness and readiness statuses across backend dependencies."""

    def __init__(
        self,
        *,
        engine: Engine | None,
        redis_manager: RedisManager,
        settings: AppSettings,
        observability: ObservabilityRegistry,
    ) -> None:
        self._engine = engine
        self._redis = redis_manager
        self._settings = settings
        self._observability = observability

    def get_liveness(self) -> LivenessResponse:
        return LivenessResponse(
            status="alive",
            service=self._settings.app_name,
            version=self._settings.app_version,
            environment=self._settings.env,
            timestamp=datetime.now(timezone.utc),
        )

    def get_readiness(self) -> tuple[ReadinessResponse, bool]:
        checks: list[DependencyStatus] = []

        # 1. PostgreSQL connectivity probe
        db_ok = False
        if self._engine is None:
            checks.append(
                DependencyStatus(
                    name="postgresql",
                    status="unhealthy",
                    required=True,
                    detail="Database engine is not initialized",
                )
            )
        else:
            try:
                db_ok = SystemCatalogRepository.ping_database(self._engine)
                checks.append(
                    DependencyStatus(
                        name="postgresql",
                        status="healthy" if db_ok else "unhealthy",
                        required=True,
                        detail="Database connectivity verified" if db_ok else "Unexpected probe result",
                    )
                )
            except (SQLAlchemyError, OSError, TimeoutError) as exc:
                logger.warning("PostgreSQL readiness probe failed: %s", type(exc).__name__)
                checks.append(
                    DependencyStatus(
                        name="postgresql",
                        status="unhealthy",
                        required=True,
                        detail=f"Database connectivity check failed ({type(exc).__name__})",
                    )
                )

        # 2. Redis connectivity probe (required only when configured as required)
        redis_health = self._redis.check_health()
        checks.append(
            DependencyStatus(
                name="redis",
                status=redis_health.status,  # type: ignore[arg-type]
                required=redis_health.required,
                detail=redis_health.detail,
            )
        )
        redis_ready = (not redis_health.required) or (redis_health.status == "healthy")

        overall_ready = db_ok and redis_ready
        self._observability.record_health_check(ready=overall_ready)

        response = ReadinessResponse(
            status="ready" if overall_ready else "not_ready",
            service=self._settings.app_name,
            version=self._settings.app_version,
            environment=self._settings.env,
            timestamp=datetime.now(timezone.utc),
            checks=checks,
        )
        return response, overall_ready
