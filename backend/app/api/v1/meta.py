"""API contract metadata and versioning policy endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status

from app.api.dependencies import get_system_service
from app.schemas.common import ApiEnvelope
from app.schemas.health import ApiMetaResponse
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
