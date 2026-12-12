"""Immutable hash-chained AuditEvent recorder and global SecurityEvent recorder."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_correlation_id, get_request_id, redact_sensitive_data
from app.db.models.governance import AuditEvent
from app.db.models.iam import SecurityEvent


def _resolve_correlation_uuid(raw: str | None) -> uuid.UUID:
    if raw:
        try:
            return uuid.UUID(raw)
        except ValueError:
            return uuid.uuid5(uuid.NAMESPACE_DNS, f"clientvault.corr.{raw}")
    return uuid.uuid4()


class AuditService:
    """Records immutable, redacted, hash-chained audit events and security events."""

    @staticmethod
    def compute_event_hash(
        *,
        firm_id: uuid.UUID,
        actor_user_id: uuid.UUID | None,
        actor_role: str,
        action: str,
        entity_type: str,
        entity_id: uuid.UUID,
        prev_event_hash: str | None,
        occurred_at: datetime,
        new_state_ref: dict[str, Any] | None,
    ) -> str:
        """Compute deterministic SHA-256 hash linking this event to prev_event_hash."""
        canonical = json.dumps(
            {
                "firm_id": str(firm_id),
                "actor_user_id": str(actor_user_id) if actor_user_id else None,
                "actor_role": actor_role,
                "action": action,
                "entity_type": entity_type,
                "entity_id": str(entity_id),
                "prev_event_hash": prev_event_hash,
                "occurred_at": occurred_at.astimezone(timezone.utc).isoformat(),
                "new_state_ref": new_state_ref,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @classmethod
    def record_firm_audit_event(
        cls,
        session: Session,
        *,
        firm_id: uuid.UUID,
        actor_user_id: uuid.UUID | None,
        actor_membership_id: uuid.UUID | None,
        actor_role: str,
        action: str,
        entity_type: str,
        entity_id: uuid.UUID,
        previous_state_ref: dict[str, Any] | None = None,
        new_state_ref: dict[str, Any] | None = None,
        correlation_id: uuid.UUID | None = None,
        request_id: str | None = None,
    ) -> AuditEvent:
        """Append a hash-chained AuditEvent inside an active tenant_session(firm_id)."""
        prev_hash = session.execute(
            select(AuditEvent.event_hash)
            .where(AuditEvent.firm_id == firm_id)
            .order_by(AuditEvent.occurred_at.desc(), AuditEvent.id.desc())
            .limit(1)
        ).scalar_one_or_none()

        occurred_at = datetime.now(timezone.utc)
        safe_prev = (
            redact_sensitive_data(previous_state_ref)
            if previous_state_ref is not None
            else None
        )
        safe_new = (
            redact_sensitive_data(new_state_ref) if new_state_ref is not None else None
        )
        corr = correlation_id or _resolve_correlation_uuid(get_correlation_id())
        req = request_id or get_request_id()

        event_hash = cls.compute_event_hash(
            firm_id=firm_id,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            prev_event_hash=prev_hash,
            occurred_at=occurred_at,
            new_state_ref=safe_new,
        )

        record = AuditEvent(
            firm_id=firm_id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            actor_role=actor_role,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            previous_state_ref=safe_prev,
            new_state_ref=safe_new,
            evidence_refs=[],
            correlation_id=corr,
            request_id=req,
            prev_event_hash=prev_hash,
            event_hash=event_hash,
            occurred_at=occurred_at,
        )
        session.add(record)
        session.flush()
        return record

    @staticmethod
    def record_security_event(
        session: Session,
        *,
        event_type: str,
        severity: str = "info",
        user_id: uuid.UUID | None = None,
        firm_id: uuid.UUID | None = None,
        ip_hash: str | None = None,
        details: dict[str, Any] | None = None,
        correlation_id: uuid.UUID | None = None,
        request_id: str | None = None,
    ) -> SecurityEvent:
        """Append a redacted global/pre-tenant SecurityEvent."""
        safe_details = redact_sensitive_data(details or {})
        corr = correlation_id or _resolve_correlation_uuid(get_correlation_id())
        req = request_id or get_request_id()
        event = SecurityEvent(
            event_type=event_type,
            severity=severity,
            user_id=user_id,
            firm_id=firm_id,
            ip_hash=ip_hash,
            correlation_id=corr,
            request_id=req,
            details=safe_details,
            occurred_at=datetime.now(timezone.utc),
        )
        session.add(event)
        session.flush()
        return event
