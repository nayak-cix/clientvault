"""Health, readiness, and API contract metadata schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DependencyStatus(BaseModel):
    """Sanitized status of an external runtime dependency."""

    model_config = ConfigDict(extra="forbid")

    name: str
    status: Literal["healthy", "unhealthy", "disabled"]
    required: bool
    detail: str


class LivenessResponse(BaseModel):
    """Application process liveness check response."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["alive"] = "alive"
    service: str
    version: str
    environment: str
    timestamp: datetime


class ReadinessResponse(BaseModel):
    """Dependency-aware readiness check response."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ready", "not_ready"]
    service: str
    version: str
    environment: str
    timestamp: datetime
    checks: list[DependencyStatus] = Field(default_factory=list)


class ApiMetaResponse(BaseModel):
    """API versioning, pagination, and compatibility metadata."""

    model_config = ConfigDict(extra="forbid")

    api_version: str
    supported_versions: list[str]
    deprecation_policy: str
    pagination_defaults: dict[str, int]
    environment: str


class CurrencyMetadataResponse(BaseModel):
    """ISO-4217 currency specification exposed by /api/v1/meta/currencies."""

    model_config = ConfigDict(extra="forbid")

    code: str
    minor_units: int
    display_name: str
    symbol: str
    status: str
