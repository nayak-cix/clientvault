"""Versioned /api/v1/periods endpoints (Domain B)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.dependencies import (
    get_period_service,
    require_permission,
    get_pagination_params,
)
from app.schemas.common import ApiEnvelope, PageMeta, PaginatedResponse, PaginationParams, SortOrder
from app.schemas.periods import (
    PeriodCloseRequest,
    PeriodCloseStatus,
    PeriodCreateRequest,
    PeriodReopenRequest,
    PeriodResponse,
    PeriodUpdateRequest,
)
from app.services.auth_service import AuthContext
from app.services.period_service import PeriodService

router = APIRouter(prefix="/periods", tags=["Accounting Periods"])


@router.post(
    "",
    response_model=ApiEnvelope[PeriodResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create a client accounting period",
)
def create_period(
    payload: PeriodCreateRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_permission("reconciliation:run")),
    service: PeriodService = Depends(get_period_service),
) -> ApiEnvelope[PeriodResponse]:
    period, created = service.create_period(ctx, payload, idempotency_key=idempotency_key)
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=period, meta={"idempotent_replay": not created})


@router.get(
    "",
    response_model=PaginatedResponse[PeriodResponse],
    status_code=status.HTTP_200_OK,
    summary="List accounting periods within the active firm",
)
def list_periods(
    client_id: uuid.UUID | None = Query(default=None),
    close_status: PeriodCloseStatus | None = Query(default=None),
    sort_by: str = Query(default="start_date", max_length=64),
    sort_order: SortOrder = Query(default="desc"),
    pagination: PaginationParams = Depends(get_pagination_params),
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: PeriodService = Depends(get_period_service),
) -> PaginatedResponse[PeriodResponse]:
    items, total = service.list_periods(
        ctx,
        offset=pagination.offset,
        limit=pagination.limit,
        client_id=client_id,
        close_status=close_status,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    total_pages = (total + pagination.page_size - 1) // pagination.page_size if total else 0
    return PaginatedResponse(
        data=items,
        pagination=PageMeta(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
            total_pages=total_pages,
        ),
    )


@router.get(
    "/{period_id}",
    response_model=ApiEnvelope[PeriodResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve a single accounting period",
)
def get_period(
    period_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: PeriodService = Depends(get_period_service),
) -> ApiEnvelope[PeriodResponse]:
    return ApiEnvelope(data=service.get_period(ctx, period_id=period_id))


@router.patch(
    "/{period_id}",
    response_model=ApiEnvelope[PeriodResponse],
    status_code=status.HTTP_200_OK,
    summary="Update open accounting period metadata",
)
def update_period(
    period_id: uuid.UUID,
    payload: PeriodUpdateRequest,
    ctx: AuthContext = Depends(require_permission("reconciliation:run")),
    service: PeriodService = Depends(get_period_service),
) -> ApiEnvelope[PeriodResponse]:
    return ApiEnvelope(data=service.update_period(ctx, period_id=period_id, payload=payload))


@router.post(
    "/{period_id}/close",
    response_model=ApiEnvelope[PeriodResponse],
    status_code=status.HTTP_200_OK,
    summary="Close an accounting period (requires close:signoff permission)",
)
def close_period(
    period_id: uuid.UUID,
    payload: PeriodCloseRequest,
    ctx: AuthContext = Depends(require_permission("close:signoff")),
    service: PeriodService = Depends(get_period_service),
) -> ApiEnvelope[PeriodResponse]:
    return ApiEnvelope(data=service.close_period(ctx, period_id=period_id, payload=payload))


@router.post(
    "/{period_id}/reopen",
    response_model=ApiEnvelope[PeriodResponse],
    status_code=status.HTTP_200_OK,
    summary="Reopen a closed period with explicit audit justification",
)
def reopen_period(
    period_id: uuid.UUID,
    payload: PeriodReopenRequest,
    ctx: AuthContext = Depends(require_permission("close:signoff")),
    service: PeriodService = Depends(get_period_service),
) -> ApiEnvelope[PeriodResponse]:
    return ApiEnvelope(data=service.reopen_period(ctx, period_id=period_id, payload=payload))
