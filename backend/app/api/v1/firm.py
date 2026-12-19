"""Versioned /api/v1/firm endpoints for firm currency governance."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, status

from app.api.dependencies import (
    get_firm_service,
    require_permission,
)
from app.schemas.common import ApiEnvelope
from app.schemas.firm import (
    FirmBaseCurrencyUpdateRequest,
    FirmBaseCurrencyUpdateResponse,
    FirmCurrencySettingsResponse,
)
from app.services.auth_service import AuthContext
from app.services.firm_service import FirmGovernanceService

router = APIRouter(prefix="/firm", tags=["Firm Governance"])


@router.get(
    "/settings",
    response_model=ApiEnvelope[FirmCurrencySettingsResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve active firm currency governance settings",
)
def get_firm_settings(
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: FirmGovernanceService = Depends(get_firm_service),
) -> ApiEnvelope[FirmCurrencySettingsResponse]:
    return ApiEnvelope(data=service.get_settings(ctx))


@router.patch(
    "/settings/base-currency",
    response_model=ApiEnvelope[FirmBaseCurrencyUpdateResponse],
    status_code=status.HTTP_200_OK,
    summary="Update firm base/reporting currency with explicit governance, audit logging, and historical preservation",
)
def update_firm_base_currency(
    payload: FirmBaseCurrencyUpdateRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_permission("users:manage")),
    service: FirmGovernanceService = Depends(get_firm_service),
) -> ApiEnvelope[FirmBaseCurrencyUpdateResponse]:
    result, created = service.update_base_currency(
        ctx, payload, idempotency_key=idempotency_key
    )
    return ApiEnvelope(data=result, meta={"idempotent_replay": not created})
