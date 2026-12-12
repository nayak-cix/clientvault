"""Tenant-scoped idempotency record repository and atomic replay/conflict helper."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, ValidationError
from app.db.models.governance import IdempotencyRecord
from app.repositories.base import TenantScopedRepository


def canonical_request_hash(payload: Any) -> str:
    """Compute deterministic SHA-256 hex digest of a canonical JSON payload."""
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def validate_idempotency_key(raw_key: str) -> str:
    cleaned = raw_key.strip()
    if len(cleaned) < 4 or len(cleaned) > 160:
        raise ValidationError("Idempotency-Key must be between 4 and 160 characters")
    return cleaned


class IdempotencyRepository(TenantScopedRepository[IdempotencyRecord]):
    model = IdempotencyRecord

    def get_active(self, *, operation: str, idempotency_key: str) -> IdempotencyRecord | None:
        now = datetime.now(timezone.utc)
        return self.session.execute(
            select(IdempotencyRecord).where(
                IdempotencyRecord.firm_id == self.firm_id,
                IdempotencyRecord.operation == operation,
                IdempotencyRecord.idempotency_key == idempotency_key,
                IdempotencyRecord.expires_at > now,
            )
        ).scalar_one_or_none()

    def check_or_raise_conflict(
        self,
        *,
        operation: str,
        idempotency_key: str,
        request_hash: str,
    ) -> IdempotencyRecord | None:
        """Return existing record on matching payload, or raise 409 on payload mismatch."""
        existing = self.session.execute(
            select(IdempotencyRecord).where(
                IdempotencyRecord.firm_id == self.firm_id,
                IdempotencyRecord.operation == operation,
                IdempotencyRecord.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        if existing.expires_at <= datetime.now(timezone.utc):
            # Expired key can be replaced cleanly
            existing.request_hash = request_hash
            return None
        if existing.request_hash != request_hash:
            raise ConflictError(
                "Idempotency key was already used with a different request payload"
            )
        return existing

    def save_record(
        self,
        *,
        operation: str,
        idempotency_key: str,
        request_hash: str,
        resource_type: str,
        resource_id: uuid.UUID,
        status_code: int,
        response_payload: dict[str, Any],
        ttl_hours: int = 24,
    ) -> IdempotencyRecord:
        expires_at = datetime.now(timezone.utc) + timedelta(hours=ttl_hours)
        existing = self.session.execute(
            select(IdempotencyRecord).where(
                IdempotencyRecord.firm_id == self.firm_id,
                IdempotencyRecord.operation == operation,
                IdempotencyRecord.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.request_hash = request_hash
            existing.resource_type = resource_type
            existing.resource_id = resource_id
            existing.status_code = status_code
            existing.response_payload = response_payload
            existing.expires_at = expires_at
            self.session.flush()
            return existing

        rec = IdempotencyRecord(
            firm_id=self.firm_id,
            operation=operation,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            resource_type=resource_type,
            resource_id=resource_id,
            status_code=status_code,
            response_payload=response_payload,
            expires_at=expires_at,
        )
        self.session.add(rec)
        self.session.flush()
        return rec
