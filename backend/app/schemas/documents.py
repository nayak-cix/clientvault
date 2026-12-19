"""Pydantic v2 schemas for Financial Documents and Evidence (Domain D)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ALLOWED_DOCUMENT_MIME_TYPES = frozenset(
    {
        "application/pdf",
        "text/csv",
        "text/plain",
        "application/json",
        "image/png",
        "image/jpeg",
        "image/tiff",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    }
)
MAX_DOCUMENT_BYTE_SIZE = 52_428_800  # 50 MiB

DocumentProcessingStatus = Literal[
    "registered",
    "validated",
    "queued",
    "processing",
    "processed",
    "failed",
    "archived",
]
StorageBackendType = Literal["configurable_fs", "s3_compatible", "azure_blob", "gcs"]


class DocumentRegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    period_id: uuid.UUID | None = None
    original_filename: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=3, max_length=128)
    byte_size: int = Field(gt=0, le=MAX_DOCUMENT_BYTE_SIZE)
    sha256_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    storage_backend: StorageBackendType = "configurable_fs"
    processing_status: Literal["registered", "validated"] = "registered"
    legal_hold: bool = False

    @field_validator("original_filename")
    @classmethod
    def _validate_filename(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or ".." in cleaned or "/" in cleaned or "\\" in cleaned or "\x00" in cleaned:
            raise ValueError("Invalid filename; path separators and traversal sequences are prohibited")
        return cleaned

    @field_validator("mime_type")
    @classmethod
    def _validate_mime(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if cleaned not in ALLOWED_DOCUMENT_MIME_TYPES:
            raise ValueError(f"Unsupported MIME type '{cleaned}'")
        return cleaned


class DocumentResponse(BaseModel):
    """Sanitized document metadata (excludes internal storage paths and KMS key IDs)."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID
    period_id: uuid.UUID | None
    original_filename: str
    mime_type: str
    byte_size: int
    sha256_digest: str
    processing_status: DocumentProcessingStatus
    legal_hold: bool
    uploaded_by_membership_id: uuid.UUID
    created_at: datetime


class EvidenceLinkCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: uuid.UUID
    transaction_id: uuid.UUID | None = None
    exception_id: uuid.UUID | None = None
    reconciliation_match_id: uuid.UUID | None = None
    notes: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _validate_target(self) -> EvidenceLinkCreateRequest:
        if (
            self.transaction_id is None
            and self.exception_id is None
            and self.reconciliation_match_id is None
        ):
            raise ValueError(
                "At least one of transaction_id, exception_id, or reconciliation_match_id is required"
            )
        return self


class EvidenceLinkResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    document_id: uuid.UUID
    transaction_id: uuid.UUID | None
    exception_id: uuid.UUID | None
    reconciliation_match_id: uuid.UUID | None
    investigation_record_id: uuid.UUID | None
    linked_by_membership_id: uuid.UUID
    notes: str | None
    created_at: datetime
