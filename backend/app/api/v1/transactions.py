"""Versioned /api/v1/accounts and /api/v1/transactions endpoints (Domain C)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.dependencies import (
    get_pagination_params,
    get_transaction_service,
    require_any_permission,
    require_permission,
)
from app.schemas.common import ApiEnvelope, PageMeta, PaginatedResponse, PaginationParams, SortOrder
from app.schemas.transactions import (
    ChartOfAccountCreateRequest,
    ChartOfAccountResponse,
    FinancialAccountCreateRequest,
    FinancialAccountResponse,
    TransactionCreateRequest,
    TransactionDirection,
    TransactionPostRequest,
    TransactionResponse,
    TransactionStatus,
    TransactionUpdateRequest,
)
from app.services.auth_service import AuthContext
from app.services.transaction_service import TransactionService

router = APIRouter(tags=["Transactions & Accounts"])


@router.post(
    "/accounts/chart-of-accounts",
    response_model=ApiEnvelope[ChartOfAccountResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create a client chart-of-accounts entry",
)
def create_chart_of_account(
    payload: ChartOfAccountCreateRequest,
    ctx: AuthContext = Depends(require_permission("reconciliation:run")),
    service: TransactionService = Depends(get_transaction_service),
) -> ApiEnvelope[ChartOfAccountResponse]:
    return ApiEnvelope(data=service.create_chart_of_account(ctx, payload))


@router.post(
    "/accounts/financial-accounts",
    response_model=ApiEnvelope[FinancialAccountResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create a client financial account mapped to a GL account",
)
def create_financial_account(
    payload: FinancialAccountCreateRequest,
    ctx: AuthContext = Depends(require_permission("reconciliation:run")),
    service: TransactionService = Depends(get_transaction_service),
) -> ApiEnvelope[FinancialAccountResponse]:
    return ApiEnvelope(data=service.create_financial_account(ctx, payload))


@router.post(
    "/transactions",
    response_model=ApiEnvelope[TransactionResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Register an idempotent financial transaction",
)
def create_transaction(
    payload: TransactionCreateRequest,
    response: Response,
    ctx: AuthContext = Depends(require_any_permission("documents:upload", "reconciliation:run")),
    service: TransactionService = Depends(get_transaction_service),
) -> ApiEnvelope[TransactionResponse]:
    tx, created = service.create_transaction(ctx, payload)
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=tx, meta={"idempotent_replay": not created})


@router.get(
    "/transactions",
    response_model=PaginatedResponse[TransactionResponse],
    status_code=status.HTTP_200_OK,
    summary="List transactions within the active firm",
)
def list_transactions(
    client_id: uuid.UUID | None = Query(default=None),
    period_id: uuid.UUID | None = Query(default=None),
    financial_account_id: uuid.UUID | None = Query(default=None),
    status_filter: TransactionStatus | None = Query(default=None, alias="status"),
    direction: TransactionDirection | None = Query(default=None),
    sort_by: str = Query(default="transaction_date", max_length=64),
    sort_order: SortOrder = Query(default="desc"),
    pagination: PaginationParams = Depends(get_pagination_params),
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: TransactionService = Depends(get_transaction_service),
) -> PaginatedResponse[TransactionResponse]:
    items, total = service.list_transactions(
        ctx,
        offset=pagination.offset,
        limit=pagination.limit,
        client_id=client_id,
        period_id=period_id,
        financial_account_id=financial_account_id,
        status=status_filter,
        direction=direction,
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
    "/transactions/{transaction_id}",
    response_model=ApiEnvelope[TransactionResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve a single transaction",
)
def get_transaction(
    transaction_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: TransactionService = Depends(get_transaction_service),
) -> ApiEnvelope[TransactionResponse]:
    return ApiEnvelope(data=service.get_transaction(ctx, transaction_id=transaction_id))


@router.patch(
    "/transactions/{transaction_id}",
    response_model=ApiEnvelope[TransactionResponse],
    status_code=status.HTTP_200_OK,
    summary="Update permitted fields on a draft ('imported') transaction",
)
def update_draft_transaction(
    transaction_id: uuid.UUID,
    payload: TransactionUpdateRequest,
    ctx: AuthContext = Depends(require_any_permission("documents:upload", "reconciliation:run")),
    service: TransactionService = Depends(get_transaction_service),
) -> ApiEnvelope[TransactionResponse]:
    return ApiEnvelope(
        data=service.update_draft_transaction(
            ctx, transaction_id=transaction_id, payload=payload
        )
    )


@router.post(
    "/transactions/{transaction_id}/post",
    response_model=ApiEnvelope[TransactionResponse],
    status_code=status.HTTP_200_OK,
    summary="Post/finalize a draft transaction (immutable thereafter)",
)
def post_transaction(
    transaction_id: uuid.UUID,
    payload: TransactionPostRequest,
    ctx: AuthContext = Depends(require_permission("adjustments:approve")),
    service: TransactionService = Depends(get_transaction_service),
) -> ApiEnvelope[TransactionResponse]:
    return ApiEnvelope(
        data=service.post_transaction(ctx, transaction_id=transaction_id, payload=payload)
    )
