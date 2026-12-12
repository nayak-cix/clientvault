"""Standardized API response envelopes, pagination, filtering, sorting, and error schemas."""

from __future__ import annotations

from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

T = TypeVar("T")

SortOrder = Literal["asc", "desc"]


class ErrorDetail(BaseModel):
    """Structured detail item for field-level or validation errors."""

    model_config = ConfigDict(extra="forbid")

    loc: list[str] = Field(default_factory=list)
    msg: str
    type: str


class ErrorBody(BaseModel):
    """Canonical error payload inside ErrorResponse."""

    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    details: list[ErrorDetail] = Field(default_factory=list)
    request_id: str | None = None
    correlation_id: str | None = None


class ErrorResponse(BaseModel):
    """Top-level standard error envelope returned by all exception handlers."""

    model_config = ConfigDict(extra="forbid")

    error: ErrorBody


class PaginationParams(BaseModel):
    """Standard query pagination parameters."""

    model_config = ConfigDict(extra="forbid")

    page: int = Field(default=1, ge=1, le=10_000)
    page_size: int = Field(default=25, ge=1, le=100)

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size

    @property
    def limit(self) -> int:
        return self.page_size


class FilterParams(BaseModel):
    """Base filtering and sorting conventions for Phase 3+ list endpoints."""

    model_config = ConfigDict(extra="forbid")

    sort_by: str = Field(default="created_at", min_length=1, max_length=64)
    sort_order: SortOrder = "desc"
    search: str | None = Field(default=None, max_length=120)

    @field_validator("sort_by")
    @classmethod
    def _validate_sort_by(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.replace("_", "").isalnum():
            raise ValueError("sort_by must contain only alphanumeric characters and underscores")
        return cleaned


class PageMeta(BaseModel):
    """Pagination metadata returned with list responses."""

    model_config = ConfigDict(extra="forbid")

    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=100)
    total_items: int = Field(ge=0)
    total_pages: int = Field(ge=0)


class PaginatedResponse(BaseModel, Generic[T]):
    """Standard paginated collection envelope."""

    data: list[T]
    pagination: PageMeta


class ApiEnvelope(BaseModel, Generic[T]):
    """Standard single-item or metadata response envelope."""

    data: T
    meta: dict[str, Any] = Field(default_factory=dict)
