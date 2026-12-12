"""Versioned /api/v1/clients endpoints (Domain A)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.dependencies import (
    get_client_service,
    get_filter_params,
    get_pagination_params,
    require_any_permission,
    require_permission,
)
from app.schemas.clients import (
    ClientCreateRequest,
    ClientLifecycleStatus,
    ClientOperationalStatusResponse,
    ClientResponse,
    ClientUpdateRequest,
)
from app.schemas.common import ApiEnvelope, FilterParams, PageMeta, PaginatedResponse, PaginationParams
from app.services.auth_service import AuthContext
from app.services.client_service import ClientService

router = APIRouter(prefix="/clients", tags=["Clients"])


@router.post(
    "",
    response_model=ApiEnvelope[ClientResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create a firm-scoped client legal entity",
)
def create_client(
    payload: ClientCreateRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_any_permission("users:manage", "close:signoff")),
    service: ClientService = Depends(get_client_service),
) -> ApiEnvelope[ClientResponse]:
    client, created = service.create_client(ctx, payload, idempotency_key=idempotency_key)
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=client, meta={"idempotent_replay": not created})


@router.get(
    "",
    response_model=PaginatedResponse[ClientResponse],
    status_code=status.HTTP_200_OK,
    summary="List clients within the active firm",
)
def list_clients(
    status_filter: ClientLifecycleStatus | None = Query(default=None, alias="status"),
    pagination: PaginationParams = Depends(get_pagination_params),
    filtering: FilterParams = Depends(get_filter_params),
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: ClientService = Depends(get_client_service),
) -> PaginatedResponse[ClientResponse]:
    items, total = service.list_clients(
        ctx,
        offset=pagination.offset,
        limit=pagination.limit,
        status=status_filter,
        search=filtering.search,
        sort_by=filtering.sort_by,
        sort_order=filtering.sort_order,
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
    "/{client_id}",
    response_model=ApiEnvelope[ClientResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve a single client in the active firm",
)
def get_client(
    client_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: ClientService = Depends(get_client_service),
) -> ApiEnvelope[ClientResponse]:
    return ApiEnvelope(data=service.get_client(ctx, client_id=client_id))


@router.patch(
    "/{client_id}",
    response_model=ApiEnvelope[ClientResponse],
    status_code=status.HTTP_200_OK,
    summary="Update client metadata",
)
def update_client(
    client_id: uuid.UUID,
    payload: ClientUpdateRequest,
    ctx: AuthContext = Depends(require_any_permission("users:manage", "close:signoff")),
    service: ClientService = Depends(get_client_service),
) -> ApiEnvelope[ClientResponse]:
    return ApiEnvelope(data=service.update_client(ctx, client_id=client_id, payload=payload))


@router.post(
    "/{client_id}/archive",
    response_model=ApiEnvelope[ClientResponse],
    status_code=status.HTTP_200_OK,
    summary="Archive a client without deleting historical financial records",
)
def archive_client(
    client_id: uuid.UUID,
    ctx: AuthContext = Depends(require_any_permission("users:manage", "retention:manage")),
    service: ClientService = Depends(get_client_service),
) -> ApiEnvelope[ClientResponse]:
    return ApiEnvelope(data=service.archive_client(ctx, client_id=client_id))


@router.get(
    "/{client_id}/status",
    response_model=ApiEnvelope[ClientOperationalStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve client operational close & exception summary",
)
def get_client_operational_status(
    client_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: ClientService = Depends(get_client_service),
) -> ApiEnvelope[ClientOperationalStatusResponse]:
    return ApiEnvelope(data=service.get_operational_status(ctx, client_id=client_id))
