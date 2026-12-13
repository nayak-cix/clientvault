"""Application liveness and dependency readiness orchestration service."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.ai.models_adapter import ModelProvider
from app.ai.ocr import OcrProvider
from app.ai.storage import AntivirusScanner, LocalFilesystemStorageAdapter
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
        storage_adapter: LocalFilesystemStorageAdapter | None = None,
        av_scanner: AntivirusScanner | None = None,
        ocr_provider: OcrProvider | None = None,
        model_provider: ModelProvider | None = None,
    ) -> None:
        self._engine = engine
        self._redis = redis_manager
        self._settings = settings
        self._observability = observability
        self._storage = storage_adapter
        self._av = av_scanner
        self._ocr = ocr_provider
        self._model = model_provider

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
        is_prod = self._settings.env in ("staging", "production")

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

        # 2. Redis connectivity probe (required only when configured as required or prod rate limiting)
        redis_health = self._redis.check_health()
        redis_required = redis_health.required or (
            is_prod and self._settings.rate_limit_require_redis_in_prod
        )
        checks.append(
            DependencyStatus(
                name="redis",
                status=redis_health.status,  # type: ignore[arg-type]
                required=redis_required,
                detail=redis_health.detail,
            )
        )
        redis_ready = (not redis_required) or (redis_health.status == "healthy")

        # 3. Document storage readiness
        storage_ready = True
        if self._storage is not None:
            st_ok, st_detail = self._storage.health_check()
            storage_required = is_prod
            storage_ready = (not storage_required) or st_ok
            checks.append(
                DependencyStatus(
                    name="document_storage",
                    status="healthy" if st_ok else "unhealthy",
                    required=storage_required,
                    detail=st_detail,
                )
            )

        # 4. Background jobs table readiness (authoritative PostgreSQL queue)
        if self._engine is not None and db_ok:
            try:
                with self._engine.connect() as conn:
                    has_jobs_tbl = bool(
                        conn.execute(
                            text("SELECT to_regclass('public.background_jobs') IS NOT NULL")
                        ).scalar_one()
                    )
                checks.append(
                    DependencyStatus(
                        name="background_jobs",
                        status="healthy" if has_jobs_tbl else "unhealthy",
                        required=True,
                        detail=(
                            "PostgreSQL background_jobs queue table verified"
                            if has_jobs_tbl
                            else "background_jobs table missing (run Alembic migrations)"
                        ),
                    )
                )
                jobs_ready = has_jobs_tbl
            except (SQLAlchemyError, OSError) as exc:
                jobs_ready = False
                checks.append(
                    DependencyStatus(
                        name="background_jobs",
                        status="unhealthy",
                        required=True,
                        detail=f"background_jobs readiness probe failed ({type(exc).__name__})",
                    )
                )
        else:
            jobs_ready = False
            checks.append(
                DependencyStatus(
                    name="background_jobs",
                    status="unhealthy",
                    required=True,
                    detail="Cannot verify background_jobs without healthy PostgreSQL connection",
                )
            )

        # 5. ClamAV malware scanning readiness
        av_ready = True
        if not self._settings.av_scan_enabled:
            checks.append(
                DependencyStatus(
                    name="clamav",
                    status="disabled",
                    required=False,
                    detail="Antivirus scanning disabled; AI document processing blocked",
                )
            )
        elif self._av is not None:
            av_required = self._settings.av_require_daemon or is_prod
            hc = getattr(self._av, "health_check", None)
            if callable(hc):
                av_ok, _engine_name, av_detail = hc()
            else:
                av_ok, av_detail = True, "Custom antivirus scanner configured"
            av_ready = (not av_required) or av_ok
            checks.append(
                DependencyStatus(
                    name="clamav",
                    status="healthy" if av_ok else "unhealthy",
                    required=av_required,
                    detail=av_detail,
                )
            )

        # 6. OCR (Tesseract & Poppler) availability
        if self._settings.ocr_provider == "disabled":
            checks.append(
                DependencyStatus(
                    name="ocr",
                    status="disabled",
                    required=False,
                    detail="OCR provider disabled",
                )
            )
        elif self._ocr is not None:
            ocr_hc = getattr(self._ocr, "health_check", None)
            if callable(ocr_hc):
                info = ocr_hc()
                tess_ok = bool(info.get("tesseract_available"))
                pop_ok = bool(info.get("poppler_available"))
                ocr_ok = tess_ok and pop_ok
                detail = (
                    f"tesseract={info.get('tesseract_version') or 'missing'}, "
                    f"poppler={'available' if pop_ok else 'missing'}, "
                    f"lang={info.get('configured_language', 'eng')}"
                )
            else:
                ocr_ok = True
                detail = f"OCR provider '{self._ocr.provider_name}' active"
            checks.append(
                DependencyStatus(
                    name="ocr",
                    status="healthy" if ocr_ok else "unhealthy",
                    required=False,
                    detail=detail,
                )
            )

        # 7. LLM provider availability (External API primary or optional Ollama)
        if self._model is not None:
            mh = self._model.health_check()
            if mh.mode == "disabled":
                llm_status = "disabled"
            elif mh.available:
                llm_status = "healthy"
            else:
                llm_status = "unhealthy"
            checks.append(
                DependencyStatus(
                    name="llm_provider",
                    status=llm_status,  # type: ignore[arg-type]
                    required=False,
                    detail=f"{mh.provider_name} ({mh.mode}, circuit={mh.circuit_state}): {mh.detail}",
                )
            )

        overall_ready = db_ok and redis_ready and storage_ready and jobs_ready and av_ready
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
