"""API contract metadata service."""

from __future__ import annotations

from app.core.config import AppSettings
from app.schemas.health import ApiMetaResponse


class SystemService:
    """Provides API versioning and pagination contract metadata."""

    def __init__(self, settings: AppSettings) -> None:
        self._settings = settings

    def get_api_metadata(self) -> ApiMetaResponse:
        return ApiMetaResponse(
            api_version="v1",
            supported_versions=["v1"],
            deprecation_policy=(
                "URI-versioned (/api/v1). Breaking changes require a new major version "
                "prefix and minimum 90-day deprecation notice."
            ),
            pagination_defaults={"default_page_size": 25, "max_page_size": 100},
            environment=self._settings.env,
        )
