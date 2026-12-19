"""Immutable hash-chained AuditEvent recorder and global SecurityEvent recorder."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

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

    _MAX_CHAIN_APPEND_ATTEMPTS = 3

    @staticmethod
    def _firm_advisory_lock_key(firm_id: uuid.UUID) -> int:
        """Derive a deterministic signed 64-bit PostgreSQL advisory lock key for firm_id."""
        digest = hashlib.sha256(f"clientvault.audit_events.{firm_id}".encode("utf-8")).digest()
        return int.from_bytes(digest[:8], byteorder="big", signed=True)

    @classmethod
    def _acquire_firm_audit_lock(cls, session: Session, firm_id: uuid.UUID) -> None:
        """Acquire a transaction-scoped advisory lock serializing audit appends per firm."""
        bind = session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            lock_key = cls._firm_advisory_lock_key(firm_id)
            session.execute(
                text("SELECT pg_advisory_xact_lock(CAST(:lock_key AS bigint))"),
                {"lock_key": lock_key},
            )

    @staticmethod
    def _get_latest_firm_event(
        session: Session,
        firm_id: uuid.UUID,
    ) -> tuple[str, datetime] | None:
        """Return (event_hash, occurred_at) of the current linear chain tip for firm_id."""
        successor = aliased(AuditEvent)
        has_successor = (
            select(successor.id)
            .where(
                successor.firm_id == firm_id,
                successor.prev_event_hash == AuditEvent.event_hash,
            )
            .exists()
        )
        row = session.execute(
            select(AuditEvent.event_hash, AuditEvent.occurred_at)
            .where(
                AuditEvent.firm_id == firm_id,
                ~has_successor,
            )
            .order_by(AuditEvent.occurred_at.desc(), AuditEvent.id.desc())
            .limit(1)
        ).first()
        if row is None:
            return None
        return row[0], row[1]

    @staticmethod
    def _is_chain_uniqueness_violation(exc: IntegrityError) -> bool:
        """Return True iff exc is a PostgreSQL UniqueViolation on audit chain indexes."""
        orig = exc.orig
        if orig is None:
            return False
        sqlstate = getattr(orig, "sqlstate", None)
        diag = getattr(orig, "diag", None)
        constraint_name = getattr(diag, "constraint_name", None) if diag is not None else None
        if sqlstate == "23505" and constraint_name in (
            "uq_audit_events_firm_prev_hash",
            "uq_audit_events_firm_genesis",
        ):
            return True
        msg = str(orig)
        return (
            "uq_audit_events_firm_prev_hash" in msg
            or "uq_audit_events_firm_genesis" in msg
        )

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
        """Append a hash-chained AuditEvent inside an active tenant_session(firm_id).

        Acquires a PostgreSQL transaction-scoped advisory lock for ``firm_id`` before
        reading the chain tip so concurrent transactions for the same firm serialize
        cleanly while different firms proceed independently.
        """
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

        # Lock per firm inside the caller's active transaction BEFORE reading the latest hash.
        cls._acquire_firm_audit_lock(session, firm_id)

        for attempt in range(cls._MAX_CHAIN_APPEND_ATTEMPTS):
            latest = cls._get_latest_firm_event(session, firm_id)
            prev_hash = latest[0] if latest is not None else None
            prev_occurred_at = latest[1] if latest is not None else None

            now = datetime.now(timezone.utc)
            if prev_occurred_at is not None and now <= prev_occurred_at:
                occurred_at = prev_occurred_at + timedelta(microseconds=1)
            else:
                occurred_at = now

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
            try:
                with session.begin_nested():
                    session.add(record)
                    session.flush()
                return record
            except IntegrityError as exc:
                if record in session:
                    session.expunge(record)
                if (
                    not cls._is_chain_uniqueness_violation(exc)
                    or attempt == cls._MAX_CHAIN_APPEND_ATTEMPTS - 1
                ):
                    raise

        raise RuntimeError("Exhausted audit chain append attempts")

    @classmethod
    def verify_firm_audit_chain(
        cls,
        session: Session,
        firm_id: uuid.UUID,
    ) -> list[AuditEvent]:
        """Verify that firm_id has a single linear, tamper-free SHA-256 audit chain.

        Traverses strictly by ``prev_event_hash -> event_hash`` linkage from the
        unique genesis event rather than relying on ``occurred_at`` ordering.
        """
        events = list(
            session.execute(
                select(AuditEvent).where(AuditEvent.firm_id == firm_id)
            ).scalars()
        )
        if not events:
            return []

        genesis_events = [e for e in events if e.prev_event_hash is None]
        if not genesis_events:
            raise ValueError(
                f"Firm {firm_id} has {len(events)} audit event(s) but no genesis event"
            )
        if len(genesis_events) > 1:
            raise ValueError(
                f"Duplicate genesis audit events ({len(genesis_events)}) for firm {firm_id}"
            )

        by_hash: dict[str, AuditEvent] = {}
        for event in events:
            if event.event_hash in by_hash:
                raise ValueError(
                    f"Duplicate event_hash {event.event_hash} for firm {firm_id}"
                )
            by_hash[event.event_hash] = event

        children_by_prev: dict[str, list[AuditEvent]] = {}
        for event in events:
            if event.prev_event_hash is None:
                continue
            if event.prev_event_hash not in by_hash:
                raise ValueError(
                    f"Dangling prev_event_hash {event.prev_event_hash} at event {event.id}"
                )
            children_by_prev.setdefault(event.prev_event_hash, []).append(event)

        for prev_hash, children in children_by_prev.items():
            if len(children) > 1:
                raise ValueError(
                    f"Forked prev_event_hash {prev_hash}: {len(children)} successors"
                )

        ordered: list[AuditEvent] = []
        visited_ids: set[uuid.UUID] = set()
        current: AuditEvent | None = genesis_events[0]
        while current is not None:
            if current.id in visited_ids:
                raise ValueError(
                    f"Cycle detected in audit chain for firm {firm_id} at event {current.id}"
                )
            visited_ids.add(current.id)
            ordered.append(current)
            next_children = children_by_prev.get(current.event_hash, [])
            current = next_children[0] if next_children else None

        if len(ordered) != len(events):
            unreachable = [str(e.id) for e in events if e.id not in visited_ids]
            raise ValueError(
                f"Disconnected audit chain components for firm {firm_id}: unreachable event(s) {unreachable}"
            )

        for event in ordered:
            expected_hash = cls.compute_event_hash(
                firm_id=event.firm_id,
                actor_user_id=event.actor_user_id,
                actor_role=event.actor_role,
                action=event.action,
                entity_type=event.entity_type,
                entity_id=event.entity_id,
                prev_event_hash=event.prev_event_hash,
                occurred_at=event.occurred_at,
                new_state_ref=event.new_state_ref,
            )
            if event.event_hash != expected_hash:
                raise ValueError(
                    f"Audit event {event.id} hash mismatch: expected {expected_hash}, got {event.event_hash}"
                )
        return ordered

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
