"""Versioned /api/v1/fx endpoints for immutable FX rates, conversion, and translation snapshots."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.dependencies import (
    get_fx_service,
    get_pagination_params,
    require_any_permission,
    require_permission,
)
from app.schemas.common import ApiEnvelope, PageMeta, PaginatedResponse, PaginationParams
from app.schemas.fx import (
    FxConversionResultResponse,
    FxConvertRequest,
    FxRateCreateRequest,
    FxRateResponse,
    FxRateType,
    FxScopeTranslationRequest,
    FxScopeTranslationResponse,
    FxSnapshotCreateRequest,
    FxSourceObjectType,
    FxTranslationSnapshotResponse,
)
from app.services.auth_service import AuthContext
from app.services.fx_service import FxConversionService

router = APIRouter(prefix="/fx", tags=["Multi-Currency FX"])


@router.post(
    "/rates",
    response_model=ApiEnvelope[FxRateResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Register an immutable firm-scoped historical FX rate",
)
def register_fx_rate(
    payload: FxRateCreateRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(
        require_any_permission("reconciliation:run", "close:signoff", "users:manage")
    ),
    service: FxConversionService = Depends(get_fx_service),
) -> ApiEnvelope[FxRateResponse]:
    rate, created = service.register_rate(ctx, payload, idempotency_key=idempotency_key)
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=rate, meta={"idempotent_replay": not created})


@router.get(
    "/rates",
    response_model=PaginatedResponse[FxRateResponse],
    status_code=status.HTTP_200_OK,
    summary="List registered historical FX rates for the active firm",
)
def list_fx_rates(
    from_currency: str | None = Query(default=None, pattern=r"^[A-Z]{3}$"),
    to_currency: str | None = Query(default=None, pattern=r"^[A-Z]{3}$"),
    rate_source: str | None = Query(default=None, min_length=1, max_length=64),
    rate_type: FxRateType | None = Query(default=None),
    as_of: datetime | None = Query(default=None),
    pagination: PaginationParams = Depends(get_pagination_params),
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: FxConversionService = Depends(get_fx_service),
) -> PaginatedResponse[FxRateResponse]:
    rows, total = service.list_rates(
        ctx,
        from_currency=from_currency,
        to_currency=to_currency,
        rate_source=rate_source,
        rate_type=rate_type,
        as_of=as_of,
        offset=pagination.offset,
        limit=pagination.page_size,
    )
    return PaginatedResponse(
        data=rows,
        pagination=PageMeta(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
            total_pages=(total + pagination.page_size - 1) // pagination.page_size,
        ),
    )


@router.post(
    "/convert",
    response_model=ApiEnvelope[FxConversionResultResponse],
    status_code=status.HTTP_200_OK,
    summary="Perform deterministic Decimal FX conversion with explicit rate provenance",
)
def convert_fx_amount(
    payload: FxConvertRequest,
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: FxConversionService = Depends(get_fx_service),
) -> ApiEnvelope[FxConversionResultResponse]:
    return ApiEnvelope(data=service.convert_amount(ctx, payload))


@router.post(
    "/snapshots",
    response_model=ApiEnvelope[FxTranslationSnapshotResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Persist an immutable FX translation or revaluation snapshot without mutating historical ledgers",
)
def create_fx_snapshot(
    payload: FxSnapshotCreateRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(
        require_any_permission("reconciliation:run", "close:signoff", "users:manage")
    ),
    service: FxConversionService = Depends(get_fx_service),
) -> ApiEnvelope[FxTranslationSnapshotResponse]:
    snap, created = service.create_snapshot(ctx, payload, idempotency_key=idempotency_key)
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=snap, meta={"idempotent_replay": not created})


@router.get(
    "/snapshots",
    response_model=PaginatedResponse[FxTranslationSnapshotResponse],
    status_code=status.HTTP_200_OK,
    summary="List immutable FX translation snapshots for auditing and reporting",
)
def list_fx_snapshots(
    source_object_type: FxSourceObjectType | None = Query(default=None),
    source_object_id: uuid.UUID | None = Query(default=None),
    client_id: uuid.UUID | None = Query(default=None),
    target_currency: str | None = Query(default=None, pattern=r"^[A-Z]{3}$"),
    pagination: PaginationParams = Depends(get_pagination_params),
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: FxConversionService = Depends(get_fx_service),
) -> PaginatedResponse[FxTranslationSnapshotResponse]:
    rows, total = service.list_snapshots(
        ctx,
        source_object_type=source_object_type,
        source_object_id=source_object_id,
        client_id=client_id,
        target_currency=target_currency,
        offset=pagination.offset,
        limit=pagination.page_size,
    )
    return PaginatedResponse(
        data=rows,
        pagination=PageMeta(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
            total_pages=(total + pagination.page_size - 1) // pagination.page_size,
        ),
    )


@router.post(
    "/translate-scope",
    response_model=ApiEnvelope[FxScopeTranslationResponse],
    status_code=status.HTTP_200_OK,
    summary="Translate transaction currency -> client functional currency -> firm reporting currency cleanly",
)
def translate_fx_scope_chain(
    payload: FxScopeTranslationRequest,
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: FxConversionService = Depends(get_fx_service),
) -> ApiEnvelope[FxScopeTranslationResponse]:
    return ApiEnvelope(data=service.translate_scope_chain(ctx, payload))
