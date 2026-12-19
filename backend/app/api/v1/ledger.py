"""Versioned /api/v1 endpoints for MC-02B Phase 2: FX policies, CoA classification, and functional-currency journals."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.dependencies import (
    get_ledger_service,
    get_pagination_params,
    require_permission,
)
from app.schemas.common import ApiEnvelope, PageMeta, PaginatedResponse, PaginationParams
from app.schemas.fx_accounting import (
    InitialRecognitionRequest,
    JournalApproveRequest,
    JournalReverseRequest,
    JournalSubmitRequest,
    JournalSupersedeRequest,
)
from app.schemas.ledger import (
    ChartOfAccountClassificationUpdateRequest,
    EntityFxPolicyResponse,
    EntityFxPolicyUpsertRequest,
    JournalEntryCreateRequest,
    JournalEntryKind,
    JournalEntryResponse,
    JournalStatus,
)
from app.schemas.transactions import ChartOfAccountResponse
from app.services.auth_service import AuthContext
from app.services.ledger_service import FunctionalLedgerService

router = APIRouter(tags=["Functional-Currency Ledger"])


@router.get(
    "/fx/policies/effective",
    response_model=ApiEnvelope[EntityFxPolicyResponse],
    status_code=status.HTTP_200_OK,
    summary="Resolve the effective IAS 21 FX accounting policy for the firm or a specific client",
)
def get_effective_fx_policy(
    client_id: uuid.UUID | None = Query(default=None),
    ctx: AuthContext = Depends(require_permission("journals:read")),
    service: FunctionalLedgerService = Depends(get_ledger_service),
) -> ApiEnvelope[EntityFxPolicyResponse]:
    return ApiEnvelope(data=service.get_effective_fx_policy(ctx, client_id=client_id))


@router.put(
    "/fx/policies",
    response_model=ApiEnvelope[EntityFxPolicyResponse],
    status_code=status.HTTP_200_OK,
    summary="Create or update a firm-default or client-override IAS 21 FX accounting policy",
)
def upsert_entity_fx_policy(
    payload: EntityFxPolicyUpsertRequest,
    response: Response,
    ctx: AuthContext = Depends(require_permission("fx:policy_manage")),
    service: FunctionalLedgerService = Depends(get_ledger_service),
) -> ApiEnvelope[EntityFxPolicyResponse]:
    policy, created = service.upsert_entity_fx_policy(ctx, payload)
    if created:
        response.status_code = status.HTTP_201_CREATED
    return ApiEnvelope(data=policy)


@router.patch(
    "/accounts/chart-of-accounts/{coa_id}/classification",
    response_model=ApiEnvelope[ChartOfAccountResponse],
    status_code=status.HTTP_200_OK,
    summary="Update IAS 21 monetary/non-monetary classification and FX role for a GL account",
)
def update_coa_classification(
    coa_id: uuid.UUID,
    payload: ChartOfAccountClassificationUpdateRequest,
    ctx: AuthContext = Depends(require_permission("fx:policy_manage")),
    service: FunctionalLedgerService = Depends(get_ledger_service),
) -> ApiEnvelope[ChartOfAccountResponse]:
    return ApiEnvelope(
        data=service.update_coa_classification(ctx, coa_id=coa_id, payload=payload)
    )


@router.post(
    "/journals",
    response_model=ApiEnvelope[JournalEntryResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create a balanced draft functional-currency double-entry journal",
)
def create_draft_journal(
    payload: JournalEntryCreateRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_permission("journals:create")),
    service: FunctionalLedgerService = Depends(get_ledger_service),
) -> ApiEnvelope[JournalEntryResponse]:
    je, created = service.create_draft_journal(
        ctx, payload, idempotency_key=idempotency_key
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=je, meta={"idempotent_replay": not created})


@router.get(
    "/journals",
    response_model=PaginatedResponse[JournalEntryResponse],
    status_code=status.HTTP_200_OK,
    summary="List functional-currency journal entries with tenant and client ABAC filtering",
)
def list_journals(
    client_id: uuid.UUID | None = Query(default=None),
    period_id: uuid.UUID | None = Query(default=None),
    status_filter: JournalStatus | None = Query(default=None, alias="status"),
    entry_kind: JournalEntryKind | None = Query(default=None),
    pagination: PaginationParams = Depends(get_pagination_params),
    ctx: AuthContext = Depends(require_permission("journals:read")),
    service: FunctionalLedgerService = Depends(get_ledger_service),
) -> PaginatedResponse[JournalEntryResponse]:
    rows, total = service.list_journals(
        ctx,
        client_id=client_id,
        period_id=period_id,
        status=status_filter,
        entry_kind=entry_kind,
        offset=pagination.offset,
        limit=pagination.limit,
    )
    total_pages = (total + pagination.page_size - 1) // pagination.page_size if total else 0
    return PaginatedResponse(
        data=rows,
        pagination=PageMeta(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
            total_pages=total_pages,
        ),
    )


@router.get(
    "/journals/{journal_id}",
    response_model=ApiEnvelope[JournalEntryResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve a functional-currency journal entry with all ledger lines and FX provenance",
)
def get_journal(
    journal_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("journals:read")),
    service: FunctionalLedgerService = Depends(get_ledger_service),
) -> ApiEnvelope[JournalEntryResponse]:
    return ApiEnvelope(data=service.get_journal(ctx, journal_id=journal_id))


@router.post(
    "/journals/recognize",
    response_model=ApiEnvelope[JournalEntryResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Recognize a foreign-currency transaction into a balanced functional-currency journal with spot-rate provenance",
)
def recognize_journal(
    payload: InitialRecognitionRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_permission("journals:create")),
    service: FunctionalLedgerService = Depends(get_ledger_service),
) -> ApiEnvelope[JournalEntryResponse]:
    je, created = service.recognize_journal(
        ctx, payload, idempotency_key=idempotency_key
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=je, meta={"idempotent_replay": not created})


@router.post(
    "/journals/{journal_id}/submit",
    response_model=ApiEnvelope[JournalEntryResponse],
    status_code=status.HTTP_200_OK,
    summary="Submit a draft journal entry for maker-checker approval",
)
def submit_journal(
    journal_id: uuid.UUID,
    payload: JournalSubmitRequest,
    ctx: AuthContext = Depends(require_permission("journals:create")),
    service: FunctionalLedgerService = Depends(get_ledger_service),
) -> ApiEnvelope[JournalEntryResponse]:
    return ApiEnvelope(
        data=service.submit_journal_for_approval(ctx, journal_id=journal_id, payload=payload)
    )


@router.post(
    "/journals/{journal_id}/approve-and-post",
    response_model=ApiEnvelope[JournalEntryResponse],
    status_code=status.HTTP_200_OK,
    summary="Approve and post a journal entry enforcing immutable requires_approval and segregation of duties",
)
def approve_and_post_journal(
    journal_id: uuid.UUID,
    payload: JournalApproveRequest,
    ctx: AuthContext = Depends(require_permission("journals:post")),
    service: FunctionalLedgerService = Depends(get_ledger_service),
) -> ApiEnvelope[JournalEntryResponse]:
    return ApiEnvelope(
        data=service.approve_and_post_journal(ctx, journal_id=journal_id, payload=payload)
    )


@router.post(
    "/journals/{journal_id}/reverse",
    response_model=ApiEnvelope[JournalEntryResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create an append-only offsetting reversal journal for a posted journal entry",
)
def reverse_journal(
    journal_id: uuid.UUID,
    payload: JournalReverseRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_permission("journals:reverse")),
    service: FunctionalLedgerService = Depends(get_ledger_service),
) -> ApiEnvelope[JournalEntryResponse]:
    je, created = service.reverse_journal(
        ctx, journal_id=journal_id, payload=payload, idempotency_key=idempotency_key
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=je, meta={"idempotent_replay": not created})


@router.post(
    "/journals/{journal_id}/supersede",
    response_model=ApiEnvelope[dict[str, JournalEntryResponse]],
    status_code=status.HTTP_201_CREATED,
    summary="Supersede a posted journal entry via explicit reversal and replacement draft journal",
)
def supersede_journal(
    journal_id: uuid.UUID,
    payload: JournalSupersedeRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_permission("journals:reverse")),
    service: FunctionalLedgerService = Depends(get_ledger_service),
) -> ApiEnvelope[dict[str, JournalEntryResponse]]:
    result, created = service.supersede_journal(
        ctx, journal_id=journal_id, payload=payload, idempotency_key=idempotency_key
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=result, meta={"idempotent_replay": not created})
