"""API contract metadata and versioning policy endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status

from app.api.dependencies import get_system_service
from app.core.currencies import list_supported_currencies
from app.schemas.common import ApiEnvelope
from app.schemas.health import ApiMetaResponse, CurrencyMetadataResponse
from app.services.system_service import SystemService

router = APIRouter(tags=["System"])


@router.get(
    "/meta",
    response_model=ApiEnvelope[ApiMetaResponse],
    status_code=status.HTTP_200_OK,
    summary="API version and contract conventions",
)
def api_metadata(
    system_service: SystemService = Depends(get_system_service),
) -> ApiEnvelope[ApiMetaResponse]:
    """Return sanitized API versioning and pagination policy metadata."""
    return ApiEnvelope(data=system_service.get_api_metadata())


@router.get(
    "/meta/currencies",
    response_model=ApiEnvelope[list[CurrencyMetadataResponse]],
    status_code=status.HTTP_200_OK,
    summary="ISO-4217 supported currency metadata and minor-unit precision rules",
)
def list_currencies() -> ApiEnvelope[list[CurrencyMetadataResponse]]:
    """Return centralized active ISO-4217 currency definitions and minor units."""
    return ApiEnvelope(
        data=[
            CurrencyMetadataResponse(
                code=item.code,
                minor_units=item.minor_units,
                display_name=item.display_name,
                symbol=item.symbol,
                status=item.status,
            )
            for item in list_supported_currencies()
        ]
    )
