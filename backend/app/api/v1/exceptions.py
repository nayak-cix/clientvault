"""Versioned /api/v1/exceptions endpoints (Domain E)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.dependencies import (
    get_current_auth,
    get_exception_service,
    get_pagination_params,
    require_permission,
)
from app.schemas.common import ApiEnvelope, PageMeta, PaginatedResponse, PaginationParams, SortOrder
from app.schemas.exceptions import (
    ExceptionActivityResponse,
    ExceptionAssignRequest,
    ExceptionClassification,
    ExceptionCreateRequest,
    ExceptionNoteRequest,
    ExceptionResponse,
    ExceptionSeverity,
    ExceptionStatus,
    ExceptionTransitionRequest,
    ExceptionUpdateRequest,
)
from app.services.auth_service import AuthContext
from app.services.exception_service import ExceptionService

router = APIRouter(prefix="/exceptions", tags=["Exceptions"])


@router.post(
    "",
    response_model=ApiEnvelope[ExceptionResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create an accounting discrepancy exception",
)
def create_exception(
    payload: ExceptionCreateRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_permission("exceptions:investigate")),
    service: ExceptionService = Depends(get_exception_service),
) -> ApiEnvelope[ExceptionResponse]:
    exc, created = service.create_exception(ctx, payload, idempotency_key=idempotency_key)
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=exc, meta={"idempotent_replay": not created})


@router.get(
    "",
    response_model=PaginatedResponse[ExceptionResponse],
    status_code=status.HTTP_200_OK,
    summary="List and filter exceptions within the active firm",
)
def list_exceptions(
    client_id: uuid.UUID | None = Query(default=None),
    period_id: uuid.UUID | None = Query(default=None),
    severity: ExceptionSeverity | None = Query(default=None),
    classification: ExceptionClassification | None = Query(default=None),
    status_filter: ExceptionStatus | None = Query(default=None, alias="status"),
    sort_by: str = Query(default="ageing_started_at", max_length=64),
    sort_order: SortOrder = Query(default="desc"),
    pagination: PaginationParams = Depends(get_pagination_params),
    ctx: AuthContext = Depends(require_permission("exceptions:read")),
    service: ExceptionService = Depends(get_exception_service),
) -> PaginatedResponse[ExceptionResponse]:
    items, total = service.list_exceptions(
        ctx,
        offset=pagination.offset,
        limit=pagination.limit,
        client_id=client_id,
        period_id=period_id,
        severity=severity,
        classification=classification,
        status=status_filter,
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
    "/{exception_id}",
    response_model=ApiEnvelope[ExceptionResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve a single exception",
)
def get_exception(
    exception_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("exceptions:read")),
    service: ExceptionService = Depends(get_exception_service),
) -> ApiEnvelope[ExceptionResponse]:
    return ApiEnvelope(data=service.get_exception(ctx, exception_id=exception_id))


@router.patch(
    "/{exception_id}",
    response_model=ApiEnvelope[ExceptionResponse],
    status_code=status.HTTP_200_OK,
    summary="Update permitted exception metadata",
)
def update_exception(
    exception_id: uuid.UUID,
    payload: ExceptionUpdateRequest,
    ctx: AuthContext = Depends(require_permission("exceptions:investigate")),
    service: ExceptionService = Depends(get_exception_service),
) -> ApiEnvelope[ExceptionResponse]:
    return ApiEnvelope(
        data=service.update_exception(ctx, exception_id=exception_id, payload=payload)
    )


@router.post(
    "/{exception_id}/assign",
    response_model=ApiEnvelope[ExceptionResponse],
    status_code=status.HTTP_200_OK,
    summary="Assign or reassign exception ownership",
)
def assign_exception(
    exception_id: uuid.UUID,
    payload: ExceptionAssignRequest,
    ctx: AuthContext = Depends(require_permission("exceptions:assign")),
    service: ExceptionService = Depends(get_exception_service),
) -> ApiEnvelope[ExceptionResponse]:
    return ApiEnvelope(
        data=service.assign_exception(ctx, exception_id=exception_id, payload=payload)
    )


@router.post(
    "/{exception_id}/transition",
    response_model=ApiEnvelope[ExceptionResponse],
    status_code=status.HTTP_200_OK,
    summary="Transition exception status through controlled workflow states",
)
def transition_exception(
    exception_id: uuid.UUID,
    payload: ExceptionTransitionRequest,
    ctx: AuthContext = Depends(get_current_auth),
    service: ExceptionService = Depends(get_exception_service),
) -> ApiEnvelope[ExceptionResponse]:
    return ApiEnvelope(
        data=service.transition_exception(ctx, exception_id=exception_id, payload=payload)
    )


@router.post(
    "/{exception_id}/notes",
    response_model=ApiEnvelope[ExceptionActivityResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Add an investigation or resolution note to an exception",
)
def add_exception_note(
    exception_id: uuid.UUID,
    payload: ExceptionNoteRequest,
    ctx: AuthContext = Depends(require_permission("exceptions:investigate")),
    service: ExceptionService = Depends(get_exception_service),
) -> ApiEnvelope[ExceptionActivityResponse]:
    return ApiEnvelope(
        data=service.add_note(ctx, exception_id=exception_id, payload=payload)
    )


@router.get(
    "/{exception_id}/activity",
    response_model=ApiEnvelope[ExceptionActivityResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve complete exception activity history",
)
def get_exception_activity(
    exception_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("exceptions:read")),
    service: ExceptionService = Depends(get_exception_service),
) -> ApiEnvelope[ExceptionActivityResponse]:
    return ApiEnvelope(
        data=service.get_activity_history(ctx, exception_id=exception_id)
    )
