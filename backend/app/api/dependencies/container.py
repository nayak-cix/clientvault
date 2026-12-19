"""Application dependency container and explicit FastAPI DI providers."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable, Iterator

from fastapi import Depends, Query, Request
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.ai.embeddings import EmbeddingProvider
from app.ai.models_adapter import ModelProvider
from app.ai.tools import ToolRegistry
from app.ai.ocr import OcrProvider
from app.ai.storage import AntivirusScanner, LocalFilesystemStorageAdapter
from app.core.config import AppSettings
from app.core.exceptions import ServiceUnavailableError
from app.db.session import tenant_session
from app.integrations.redis_client import RedisManager, TypedCache
from app.observability.metrics import ObservabilityRegistry
from app.schemas.common import FilterParams, PaginationParams, SortOrder
from app.security.mfa import TotpService
from app.security.notifications import EmailNotificationProvider
from app.security.passwords import PasswordHasherService
from app.security.rate_limit import RateLimiter
from app.services.agent_orchestration_service import AgentOrchestrationService
from app.services.ai_document_service import AiDocumentService
from app.services.ai_intelligence_service import AiIntelligenceService
from app.services.ai_policy_service import AiPolicyService
from app.services.auth_service import AuthContext, AuthService
from app.services.authorization_service import AuthorizationService
from app.services.client_service import ClientService
from app.services.document_ingestion_service import DocumentIngestionService
from app.services.document_service import DocumentService
from app.services.evaluation_service import EvaluationService
from app.services.exception_service import ExceptionService
from app.services.firm_service import FirmGovernanceService
from app.services.fx_revaluation_service import FxRevaluationService
from app.services.fx_service import FxConversionService
from app.services.fx_settlement_service import FxSettlementService
from app.services.health_service import HealthService
from app.services.ledger_service import FunctionalLedgerService
from app.services.presentation_translation_service import PresentationTranslationService
from app.services.mfa_service import MfaService
from app.services.period_service import PeriodService
from app.services.rag_ingestion_service import RagIngestionService
from app.services.rag_retrieval_service import RagRetrievalService
from app.services.reconciliation_service import ReconciliationService
from app.services.system_service import SystemService
from app.services.tool_execution_service import ToolExecutionService
from app.services.transaction_service import TransactionService
from app.workers.jobs import BackgroundJobDispatcher

_STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@dataclass(frozen=True)
class AppContainer:
    """Explicit runtime dependency container stored on app.state.container."""

    settings: AppSettings
    engine: Engine | None
    session_factory: sessionmaker[Session] | None
    redis_manager: RedisManager
    cache: TypedCache
    job_dispatcher: BackgroundJobDispatcher | None
    observability: ObservabilityRegistry
    password_hasher: PasswordHasherService
    rate_limiter: RateLimiter
    email_provider: EmailNotificationProvider
    totp_service: TotpService
    storage_adapter: LocalFilesystemStorageAdapter
    av_scanner: AntivirusScanner
    ocr_provider: OcrProvider
    model_provider: ModelProvider
    embedding_provider: EmbeddingProvider
    tool_registry: ToolRegistry


def get_container(request: Request) -> AppContainer:
    """Retrieve initialized AppContainer from FastAPI application state."""
    container: AppContainer | None = getattr(request.app.state, "container", None)
    if container is None:
        raise ServiceUnavailableError("Application dependency container is not initialized")
    return container


def get_app_settings(
    container: AppContainer = Depends(get_container),
) -> AppSettings:
    """Provide validated AppSettings."""
    return container.settings


def get_health_service(
    container: AppContainer = Depends(get_container),
) -> HealthService:
    """Construct HealthService with explicit engine, Redis, storage, AV, OCR, LLM, settings, and metrics."""
    return HealthService(
        engine=container.engine,
        redis_manager=container.redis_manager,
        settings=container.settings,
        observability=container.observability,
        storage_adapter=container.storage_adapter,
        av_scanner=container.av_scanner,
        ocr_provider=container.ocr_provider,
        model_provider=container.model_provider,
    )


def get_system_service(
    settings: AppSettings = Depends(get_app_settings),
) -> SystemService:
    """Construct SystemService for API contract metadata."""
    return SystemService(settings=settings)


def get_auth_service(
    container: AppContainer = Depends(get_container),
) -> AuthService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return AuthService(
        session_factory=container.session_factory,
        settings=container.settings,
        password_hasher=container.password_hasher,
        rate_limiter=container.rate_limiter,
        email_provider=container.email_provider,
    )


def get_mfa_service(
    container: AppContainer = Depends(get_container),
    auth_service: AuthService = Depends(get_auth_service),
) -> MfaService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return MfaService(
        session_factory=container.session_factory,
        settings=container.settings,
        totp_service=container.totp_service,
        password_hasher=container.password_hasher,
        rate_limiter=container.rate_limiter,
        auth_service=auth_service,
    )


def get_authorization_service(
    container: AppContainer = Depends(get_container),
) -> AuthorizationService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return AuthorizationService(
        session_factory=container.session_factory,
        settings=container.settings,
        password_hasher=container.password_hasher,
        email_provider=container.email_provider,
    )


def get_client_service(
    container: AppContainer = Depends(get_container),
) -> ClientService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return ClientService(session_factory=container.session_factory)


def get_period_service(
    container: AppContainer = Depends(get_container),
) -> PeriodService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return PeriodService(session_factory=container.session_factory)


def get_transaction_service(
    container: AppContainer = Depends(get_container),
) -> TransactionService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return TransactionService(session_factory=container.session_factory)


def get_document_service(
    container: AppContainer = Depends(get_container),
) -> DocumentService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return DocumentService(
        session_factory=container.session_factory, settings=container.settings
    )


def get_exception_service(
    container: AppContainer = Depends(get_container),
) -> ExceptionService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return ExceptionService(session_factory=container.session_factory)


def get_fx_service(
    container: AppContainer = Depends(get_container),
) -> FxConversionService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return FxConversionService(
        session_factory=container.session_factory, settings=container.settings
    )


def get_ledger_service(
    container: AppContainer = Depends(get_container),
) -> FunctionalLedgerService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return FunctionalLedgerService(
        session_factory=container.session_factory, settings=container.settings
    )


def get_fx_revaluation_service(
    container: AppContainer = Depends(get_container),
) -> FxRevaluationService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return FxRevaluationService(
        session_factory=container.session_factory, settings=container.settings
    )


def get_fx_settlement_service(
    container: AppContainer = Depends(get_container),
) -> FxSettlementService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return FxSettlementService(
        session_factory=container.session_factory, settings=container.settings
    )


def get_presentation_translation_service(
    container: AppContainer = Depends(get_container),
) -> PresentationTranslationService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return PresentationTranslationService(
        session_factory=container.session_factory, settings=container.settings
    )


def get_firm_service(
    container: AppContainer = Depends(get_container),
) -> FirmGovernanceService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return FirmGovernanceService(session_factory=container.session_factory)


def get_reconciliation_service(
    container: AppContainer = Depends(get_container),
) -> ReconciliationService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return ReconciliationService(session_factory=container.session_factory)


def get_document_ingestion_service(
    container: AppContainer = Depends(get_container),
) -> DocumentIngestionService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return DocumentIngestionService(
        session_factory=container.session_factory,
        settings=container.settings,
        storage=container.storage_adapter,
        av_scanner=container.av_scanner,
    )


def get_ai_document_service(
    container: AppContainer = Depends(get_container),
) -> AiDocumentService:
    if container.session_factory is None or container.job_dispatcher is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return AiDocumentService(
        session_factory=container.session_factory,
        settings=container.settings,
        storage=container.storage_adapter,
        ocr_provider=container.ocr_provider,
        model_provider=container.model_provider,
        job_dispatcher=container.job_dispatcher,
        observability=container.observability,
        embedding_provider=container.embedding_provider,
    )


def get_ai_intelligence_service(
    container: AppContainer = Depends(get_container),
) -> AiIntelligenceService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return AiIntelligenceService(
        session_factory=container.session_factory,
        settings=container.settings,
        ocr_provider=container.ocr_provider,
        model_provider=container.model_provider,
        observability=container.observability,
    )


def get_ai_policy_service(
    container: AppContainer = Depends(get_container),
) -> AiPolicyService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return AiPolicyService(
        session_factory=container.session_factory,
        settings=container.settings,
        model_provider=container.model_provider,
    )


def get_rag_ingestion_service(
    container: AppContainer = Depends(get_container),
) -> RagIngestionService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return RagIngestionService(
        session_factory=container.session_factory,
        settings=container.settings,
        embedding_provider=container.embedding_provider,
        observability=container.observability,
    )


def get_rag_retrieval_service(
    container: AppContainer = Depends(get_container),
) -> RagRetrievalService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return RagRetrievalService(
        session_factory=container.session_factory,
        settings=container.settings,
        embedding_provider=container.embedding_provider,
        model_provider=container.model_provider,
        observability=container.observability,
    )


def get_tool_execution_service(
    container: AppContainer = Depends(get_container),
) -> ToolExecutionService:
    if container.session_factory is None or container.job_dispatcher is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return ToolExecutionService(
        session_factory=container.session_factory,
        settings=container.settings,
        storage_adapter=container.storage_adapter,
        ocr_provider=container.ocr_provider,
        model_provider=container.model_provider,
        embedding_provider=container.embedding_provider,
        job_dispatcher=container.job_dispatcher,
        observability=container.observability,
        registry=container.tool_registry,
    )


def get_agent_orchestration_service(
    container: AppContainer = Depends(get_container),
    tool_service: ToolExecutionService = Depends(get_tool_execution_service),
) -> AgentOrchestrationService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return AgentOrchestrationService(
        session_factory=container.session_factory,
        settings=container.settings,
        tool_service=tool_service,
        model_provider=container.model_provider,
        observability=container.observability,
    )


def get_evaluation_service(
    container: AppContainer = Depends(get_container),
    rag_service: RagRetrievalService = Depends(get_rag_retrieval_service),
) -> EvaluationService:
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    return EvaluationService(
        session_factory=container.session_factory,
        settings=container.settings,
        observability=container.observability,
        rag_service=rag_service,
        tool_registry=container.tool_registry,
    )


def _authenticate_request(
    request: Request,
    *,
    auth_service: AuthService,
    settings: AppSettings,
    allow_mfa_pending: bool,
) -> AuthContext:
    raw_session = request.cookies.get(settings.session_cookie_name)
    require_csrf = request.method.upper() in _STATE_CHANGING_METHODS
    csrf_header = request.headers.get("X-CSRF-Token")
    return auth_service.authenticate_session(
        raw_session_token=raw_session,
        require_csrf=require_csrf,
        provided_csrf_token=csrf_header,
        allow_mfa_pending=allow_mfa_pending,
    )


def get_current_auth(
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),
    settings: AppSettings = Depends(get_app_settings),
) -> AuthContext:
    """Require a fully authenticated (non-MFA-pending) session and valid CSRF token."""
    return _authenticate_request(
        request,
        auth_service=auth_service,
        settings=settings,
        allow_mfa_pending=False,
    )


def get_mfa_challenge_auth(
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),
    settings: AppSettings = Depends(get_app_settings),
) -> AuthContext:
    """Allow active or MFA-pending sessions strictly for MFA challenge completion / logout."""
    return _authenticate_request(
        request,
        auth_service=auth_service,
        settings=settings,
        allow_mfa_pending=True,
    )


def require_permission(permission: str) -> Callable[..., AuthContext]:
    """Dependency factory enforcing deny-by-default firm context & permission checks."""

    def _dependency(
        ctx: AuthContext = Depends(get_current_auth),
    ) -> AuthContext:
        AuthorizationService.authorize(ctx, required_permission=permission)
        return ctx

    return _dependency


def require_any_permission(*permissions: str) -> Callable[..., AuthContext]:
    """Dependency factory enforcing deny-by-default firm context & any-of permission checks."""

    def _dependency(
        ctx: AuthContext = Depends(get_current_auth),
    ) -> AuthContext:
        AuthorizationService.authorize_any(ctx, required_permissions=permissions)
        return ctx

    return _dependency


@contextmanager
def open_tenant_db_session(
    container: AppContainer, firm_id: uuid.UUID
) -> Iterator[Session]:
    """Open a tenant-isolated ACID transaction using Phase 1 tenant_session().

    Phase 3 authenticated route dependencies must derive firm_id exclusively from
    verified membership/session claims and pass it through this single boundary.
    """
    if container.session_factory is None:
        raise ServiceUnavailableError("Database session factory is not initialized")
    with tenant_session(container.session_factory, firm_id) as session:
        yield session


def get_pagination_params(
    page: int = Query(default=1, ge=1, le=10_000, description="1-based page number"),
    page_size: int = Query(default=25, ge=1, le=100, description="Items per page (max 100)"),
) -> PaginationParams:
    """Standardized pagination query dependency."""
    return PaginationParams(page=page, page_size=page_size)


def get_filter_params(
    sort_by: str = Query(default="created_at", min_length=1, max_length=64),
    sort_order: SortOrder = Query(default="desc"),
    search: str | None = Query(default=None, max_length=120),
) -> FilterParams:
    """Standardized filtering and sorting query dependency."""
    return FilterParams(sort_by=sort_by, sort_order=sort_order, search=search)
