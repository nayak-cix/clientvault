"""Versioned /api/v1 endpoints for MC-02B Phases 4, 5, and 7: revaluations, settlements, and translations."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Response, status

from app.api.dependencies import (
    get_fx_revaluation_service,
    get_fx_settlement_service,
    get_presentation_translation_service,
    require_permission,
)
from app.schemas.common import ApiEnvelope
from app.schemas.fx_accounting import (
    ConsolidationTranslationRequest,
    ConsolidationTranslationResponse,
    FxRevaluationApproveRequest,
    FxRevaluationCreateRequest,
    FxRevaluationReverseRequest,
    FxRevaluationRunResponse,
    PresentationTranslationRequest,
    PresentationTranslationRunResponse,
    SettlementAllocationRequest,
    SettlementAllocationResponse,
)
from app.services.auth_service import AuthContext
from app.services.fx_revaluation_service import FxRevaluationService
from app.services.fx_settlement_service import FxSettlementService
from app.services.presentation_translation_service import PresentationTranslationService

router = APIRouter(tags=["IAS 21 FX Accounting"])


@router.post(
    "/fx/revaluations",
    response_model=ApiEnvelope[FxRevaluationRunResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Execute an idempotent period-end monetary FX revaluation run",
)
def run_fx_revaluation(
    payload: FxRevaluationCreateRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_permission("fx:revalue")),
    service: FxRevaluationService = Depends(get_fx_revaluation_service),
) -> ApiEnvelope[FxRevaluationRunResponse]:
    run, created = service.run_revaluation(
        ctx, payload, idempotency_key=idempotency_key
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=run, meta={"idempotent_replay": not created})


@router.get(
    "/fx/revaluations/{run_id}",
    response_model=ApiEnvelope[FxRevaluationRunResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve an FX revaluation run and its per-account line detail",
)
def get_fx_revaluation(
    run_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("journals:read")),
    service: FxRevaluationService = Depends(get_fx_revaluation_service),
) -> ApiEnvelope[FxRevaluationRunResponse]:
    return ApiEnvelope(data=service.get_revaluation_run(ctx, run_id=run_id))


@router.post(
    "/fx/revaluations/{run_id}/approve-and-post",
    response_model=ApiEnvelope[FxRevaluationRunResponse],
    status_code=status.HTTP_200_OK,
    summary="Approve and post a pending FX revaluation run enforcing segregation of duties",
)
def approve_and_post_fx_revaluation(
    run_id: uuid.UUID,
    payload: FxRevaluationApproveRequest,
    ctx: AuthContext = Depends(require_permission("journals:post")),
    service: FxRevaluationService = Depends(get_fx_revaluation_service),
) -> ApiEnvelope[FxRevaluationRunResponse]:
    return ApiEnvelope(
        data=service.approve_and_post_revaluation(ctx, run_id=run_id, payload=payload)
    )


@router.post(
    "/fx/revaluations/{run_id}/reverse",
    response_model=ApiEnvelope[FxRevaluationRunResponse],
    status_code=status.HTTP_200_OK,
    summary="Reverse a posted FX revaluation run into the subsequent open accounting period",
)
def reverse_fx_revaluation(
    run_id: uuid.UUID,
    payload: FxRevaluationReverseRequest,
    ctx: AuthContext = Depends(require_permission("journals:reverse")),
    service: FxRevaluationService = Depends(get_fx_revaluation_service),
) -> ApiEnvelope[FxRevaluationRunResponse]:
    return ApiEnvelope(
        data=service.reverse_revaluation_to_next_period(
            ctx, run_id=run_id, payload=payload
        )
    )


@router.post(
    "/fx/settlements",
    response_model=ApiEnvelope[SettlementAllocationResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Record a full, partial, or subsequent settlement allocation and realized FX journal",
)
def record_fx_settlement(
    payload: SettlementAllocationRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_permission("journals:create")),
    service: FxSettlementService = Depends(get_fx_settlement_service),
) -> ApiEnvelope[SettlementAllocationResponse]:
    alloc, created = service.record_settlement(
        ctx, payload, idempotency_key=idempotency_key
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=alloc, meta={"idempotent_replay": not created})


@router.get(
    "/fx/settlements/origin/{origin_ledger_entry_id}",
    response_model=ApiEnvelope[list[SettlementAllocationResponse]],
    status_code=status.HTTP_200_OK,
    summary="List all settlement allocations linked to an originating monetary ledger entry",
)
def list_fx_settlements_for_origin(
    origin_ledger_entry_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("journals:read")),
    service: FxSettlementService = Depends(get_fx_settlement_service),
) -> ApiEnvelope[list[SettlementAllocationResponse]]:
    return ApiEnvelope(
        data=service.list_allocations_for_origin(
            ctx, origin_ledger_entry_id=origin_ledger_entry_id
        )
    )


@router.post(
    "/reporting/translations",
    response_model=ApiEnvelope[PresentationTranslationRunResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Run a non-mutating functional-to-presentation currency trial balance translation",
)
def translate_entity_to_presentation(
    payload: PresentationTranslationRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_permission("reporting:translate")),
    service: PresentationTranslationService = Depends(
        get_presentation_translation_service
    ),
) -> ApiEnvelope[PresentationTranslationRunResponse]:
    run, created = service.translate_entity(
        ctx, payload, idempotency_key=idempotency_key
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=run, meta={"idempotent_replay": not created})


@router.post(
    "/reporting/consolidations",
    response_model=ApiEnvelope[ConsolidationTranslationResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Translate and aggregate an explicit caller-selected entity group with per-entity ABAC checks",
)
def translate_consolidation_group(
    payload: ConsolidationTranslationRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_permission("reporting:translate")),
    service: PresentationTranslationService = Depends(
        get_presentation_translation_service
    ),
) -> ApiEnvelope[ConsolidationTranslationResponse]:
    res, created = service.translate_consolidation(
        ctx, payload, idempotency_key=idempotency_key
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(data=res, meta={"idempotent_replay": not created})
