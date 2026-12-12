"""Versioned /api/v1/reconciliations endpoints (Domain F)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.dependencies import (
    get_pagination_params,
    get_reconciliation_service,
    require_permission,
)
from app.schemas.common import ApiEnvelope, PageMeta, PaginatedResponse, PaginationParams, SortOrder
from app.schemas.reconciliations import (
    ReconciliationMatchCreateRequest,
    ReconciliationMatchResponse,
    ReconciliationMatchStatus,
    ReconciliationRunCreateRequest,
    ReconciliationRunResponse,
    ReconciliationRunStatus,
    ReconciliationRunStatusRequest,
)
from app.services.auth_service import AuthContext
from app.services.reconciliation_service import ReconciliationService

router = APIRouter(prefix="/reconciliations", tags=["Reconciliations"])


@router.post(
    "/runs",
    response_model=ApiEnvelope[ReconciliationRunResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create an idempotent reconciliation run",
)
def create_reconciliation_run(
    payload: ReconciliationRunCreateRequest,
    response: Response,
    ctx: AuthContext = Depends(require_permission("reconciliation:run")),
    service: ReconciliationService = Depends(get_reconciliation_service),
) -> ApiEnvelope[ReconciliationRunResponse]:
    run, created = service.create_run(ctx, payload)
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=run, meta={"idempotent_replay": not created})


@router.get(
    "/runs",
    response_model=PaginatedResponse[ReconciliationRunResponse],
    status_code=status.HTTP_200_OK,
    summary="List reconciliation runs within the active firm",
)
def list_reconciliation_runs(
    client_id: uuid.UUID | None = Query(default=None),
    period_id: uuid.UUID | None = Query(default=None),
    run_status: ReconciliationRunStatus | None = Query(default=None),
    sort_by: str = Query(default="created_at", max_length=64),
    sort_order: SortOrder = Query(default="desc"),
    pagination: PaginationParams = Depends(get_pagination_params),
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: ReconciliationService = Depends(get_reconciliation_service),
) -> PaginatedResponse[ReconciliationRunResponse]:
    items, total = service.list_runs(
        ctx,
        offset=pagination.offset,
        limit=pagination.limit,
        client_id=client_id,
        period_id=period_id,
        run_status=run_status,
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
    "/runs/{run_id}",
    response_model=ApiEnvelope[ReconciliationRunResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve a single reconciliation run",
)
def get_reconciliation_run(
    run_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: ReconciliationService = Depends(get_reconciliation_service),
) -> ApiEnvelope[ReconciliationRunResponse]:
    return ApiEnvelope(data=service.get_run(ctx, run_id=run_id))


@router.post(
    "/runs/{run_id}/status",
    response_model=ApiEnvelope[ReconciliationRunResponse],
    status_code=status.HTTP_200_OK,
    summary="Transition reconciliation run status with optimistic locking",
)
def update_reconciliation_run_status(
    run_id: uuid.UUID,
    payload: ReconciliationRunStatusRequest,
    ctx: AuthContext = Depends(require_permission("reconciliation:run")),
    service: ReconciliationService = Depends(get_reconciliation_service),
) -> ApiEnvelope[ReconciliationRunResponse]:
    return ApiEnvelope(
        data=service.update_run_status(ctx, run_id=run_id, payload=payload)
    )


@router.post(
    "/runs/{run_id}/matches",
    response_model=ApiEnvelope[ReconciliationMatchResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Register a reconciliation match or discrepancy record",
)
def register_reconciliation_match(
    run_id: uuid.UUID,
    payload: ReconciliationMatchCreateRequest,
    ctx: AuthContext = Depends(require_permission("reconciliation:run")),
    service: ReconciliationService = Depends(get_reconciliation_service),
) -> ApiEnvelope[ReconciliationMatchResponse]:
    return ApiEnvelope(data=service.register_match(ctx, run_id=run_id, payload=payload))


@router.get(
    "/runs/{run_id}/matches",
    response_model=ApiEnvelope[list[ReconciliationMatchResponse]],
    status_code=status.HTTP_200_OK,
    summary="List recorded matches for a reconciliation run",
)
def list_reconciliation_matches(
    run_id: uuid.UUID,
    match_status: ReconciliationMatchStatus | None = Query(default=None),
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: ReconciliationService = Depends(get_reconciliation_service),
) -> ApiEnvelope[list[ReconciliationMatchResponse]]:
    return ApiEnvelope(
        data=service.list_matches(ctx, run_id=run_id, match_status=match_status)
    )
