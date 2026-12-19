"""FastAPI application factory and startup/shutdown lifecycle management."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.ai.embeddings import EmbeddingProvider, build_embedding_provider
from app.ai.models_adapter import ModelProvider, build_model_provider
from app.ai.tools import ToolRegistry, build_default_tool_registry
from app.ai.ocr import (
    CompositeOcrProvider,
    DeterministicPdfAndTextOcrProvider,
    OcrProvider,
    TesseractOcrProvider,
)
from app.ai.storage import (
    AntivirusScanner,
    HybridClamAVScanner,
    LocalFilesystemStorageAdapter,
)
from app.api.dependencies.container import AppContainer
from app.api.v1.router import v1_router
from app.core.config import AppSettings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.db.session import engine_from_settings
from app.integrations.redis_client import RedisManager, TypedCache
from app.observability.metrics import ObservabilityRegistry
from app.observability.tracing import PersistentTraceRecorder
from app.security.mfa import TotpService
from app.security.notifications import EmailNotificationProvider, LoggingNullEmailProvider
from app.security.passwords import PasswordHasherService
from app.security.rate_limit import HybridRateLimiter
from app.security.tokens import SecretBox
from app.workers.jobs import BackgroundJobDispatcher
from app.workers.retry import RetryPolicy

logger = logging.getLogger("clientvault.app")


def create_app(
    settings: AppSettings | None = None,
    *,
    engine_override: Engine | None = None,
    redis_manager_override: RedisManager | None = None,
    email_provider_override: EmailNotificationProvider | None = None,
    storage_override: LocalFilesystemStorageAdapter | None = None,
    av_scanner_override: AntivirusScanner | None = None,
    ocr_provider_override: OcrProvider | None = None,
    model_provider_override: ModelProvider | None = None,
    embedding_provider_override: EmbeddingProvider | None = None,
    tool_registry_override: ToolRegistry | None = None,
) -> FastAPI:
    """Create and configure a ClientVault FastAPI application instance."""
    resolved_settings = settings or get_settings()
    configure_logging(
        level=resolved_settings.log_level,
        log_format=resolved_settings.log_format,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owns_engine = False
        engine: Engine | None = engine_override
        if engine is None and resolved_settings.database_url is not None:
            engine = engine_from_settings(resolved_settings.to_database_settings())
            owns_engine = True

        session_factory: sessionmaker[Session] | None = (
            sessionmaker(bind=engine, expire_on_commit=False, future=True)
            if engine is not None
            else None
        )

        redis_manager = redis_manager_override or RedisManager(
            redis_url=(
                resolved_settings.redis_url.get_secret_value()
                if resolved_settings.redis_url is not None
                else None
            ),
            required=resolved_settings.redis_required,
            socket_timeout_seconds=resolved_settings.redis_socket_timeout_seconds,
            connect_timeout_seconds=resolved_settings.redis_connect_timeout_seconds,
        )
        if redis_manager_override is None and redis_manager.is_configured:
            try:
                redis_manager.connect()
            except Exception as exc:
                logger.warning(
                    "Redis startup connection failed (%s)", type(exc).__name__
                )
                if resolved_settings.redis_required:
                    raise

        cache = TypedCache(
            redis_manager,
            default_ttl_seconds=resolved_settings.redis_default_ttl_seconds,
        )
        dispatcher = (
            BackgroundJobDispatcher(
                session_factory,
                retry_policy=RetryPolicy(
                    max_attempts=resolved_settings.job_max_attempts,
                    base_backoff_seconds=resolved_settings.job_base_backoff_seconds,
                    max_backoff_seconds=resolved_settings.job_max_backoff_seconds,
                ),
            )
            if session_factory is not None
            else None
        )
        observability = ObservabilityRegistry()
        if session_factory is not None:
            observability.set_trace_recorder(
                PersistentTraceRecorder(
                    session_factory=session_factory,
                    settings=resolved_settings,
                    observability=observability,
                )
            )
        password_hasher = PasswordHasherService(
            time_cost=resolved_settings.argon2_time_cost,
            memory_cost_kib=resolved_settings.argon2_memory_cost_kib,
            parallelism=resolved_settings.argon2_parallelism,
            check_compromised=resolved_settings.compromised_password_check_enabled,
        )
        rate_limiter = HybridRateLimiter(
            redis_manager=redis_manager,
            env=resolved_settings.env,
            require_redis_in_prod=resolved_settings.rate_limit_require_redis_in_prod,
        )
        email_provider = email_provider_override or LoggingNullEmailProvider()
        secret_box = SecretBox(
            key_material=(
                resolved_settings.mfa_encryption_key.get_secret_value()
                if resolved_settings.mfa_encryption_key is not None
                else None
            ),
            key_id=resolved_settings.encryption_key_id,
            env=resolved_settings.env,
        )
        totp_service = TotpService(
            secret_box=secret_box,
            issuer_name=resolved_settings.mfa_issuer_name,
        )
        doc_key_material = (
            resolved_settings.document_encryption_key.get_secret_value()
            if resolved_settings.document_encryption_key is not None
            else (
                resolved_settings.mfa_encryption_key.get_secret_value()
                if resolved_settings.mfa_encryption_key is not None
                else None
            )
        )
        storage_adapter = storage_override or LocalFilesystemStorageAdapter(
            resolved_settings.evidence_base_path,
            key_material=doc_key_material,
            key_id=resolved_settings.encryption_key_id,
            keyring=resolved_settings.document_encryption_keys,
            env=resolved_settings.env,
        )
        av_scanner = av_scanner_override or HybridClamAVScanner(
            socket_path=resolved_settings.clamd_socket_path,
            host=resolved_settings.clamd_host,
            port=resolved_settings.clamd_port,
            connect_timeout_seconds=resolved_settings.av_connect_timeout_seconds,
            max_scan_bytes=resolved_settings.av_max_scan_bytes,
            require_daemon=resolved_settings.av_require_daemon,
        )
        if ocr_provider_override is not None:
            ocr_provider = ocr_provider_override
        elif resolved_settings.ocr_provider == "tesseract":
            ocr_provider = TesseractOcrProvider(
                timeout_seconds=resolved_settings.ocr_timeout_seconds,
                dpi=resolved_settings.ocr_pdf_dpi,
                language=resolved_settings.ocr_language,
                max_image_bytes=resolved_settings.ocr_max_image_bytes,
            )
        elif resolved_settings.ocr_provider == "pdf_text":
            ocr_provider = DeterministicPdfAndTextOcrProvider()
        else:
            ocr_provider = CompositeOcrProvider(
                optical=TesseractOcrProvider(
                    timeout_seconds=resolved_settings.ocr_timeout_seconds,
                    dpi=resolved_settings.ocr_pdf_dpi,
                    language=resolved_settings.ocr_language,
                    max_image_bytes=resolved_settings.ocr_max_image_bytes,
                )
            )
        model_provider = model_provider_override or build_model_provider(resolved_settings)
        embedding_provider = embedding_provider_override or build_embedding_provider(
            resolved_settings
        )
        tool_registry = tool_registry_override or build_default_tool_registry()

        app.state.container = AppContainer(
            settings=resolved_settings,
            engine=engine,
            session_factory=session_factory,
            redis_manager=redis_manager,
            cache=cache,
            job_dispatcher=dispatcher,
            observability=observability,
            password_hasher=password_hasher,
            rate_limiter=rate_limiter,
            email_provider=email_provider,
            totp_service=totp_service,
            storage_adapter=storage_adapter,
            av_scanner=av_scanner,
            ocr_provider=ocr_provider,
            model_provider=model_provider,
            embedding_provider=embedding_provider,
            tool_registry=tool_registry,
        )
        logger.info("ClientVault backend started (env=%s)", resolved_settings.env)

        try:
            yield
        finally:
            logger.info("ClientVault backend shutting down")
            if redis_manager_override is None:
                redis_manager.close()
            if owns_engine and engine is not None:
                engine.dispose()

    docs_url = f"{resolved_settings.api_prefix}/docs" if resolved_settings.docs_enabled else None
    redoc_url = (
        f"{resolved_settings.api_prefix}/redoc" if resolved_settings.docs_enabled else None
    )
    openapi_url = (
        f"{resolved_settings.api_prefix}/openapi.json"
        if resolved_settings.docs_enabled
        else None
    )

    app = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
        lifespan=lifespan,
    )

    app.add_middleware(
        RequestContextMiddleware,
        max_body_bytes=resolved_settings.max_request_body_bytes,
        max_upload_body_bytes=resolved_settings.max_document_upload_bytes,
    )
    if resolved_settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=resolved_settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "Idempotency-Key",
                "X-CSRF-Token",
                "X-Request-ID",
                "X-Correlation-ID",
            ],
            expose_headers=["X-Request-ID", "X-Correlation-ID"],
        )

    register_exception_handlers(app)
    app.include_router(v1_router, prefix=resolved_settings.api_prefix)
    return app
