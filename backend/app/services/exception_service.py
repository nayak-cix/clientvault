"""Exception Management application service (Domain E)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.db.session import tenant_session
from app.repositories.clients import ClientRepository
from app.repositories.exceptions import ExceptionRepository
from app.repositories.iam import RbacRepository
from app.repositories.idempotency import (
    IdempotencyRepository,
    canonical_request_hash,
    validate_idempotency_key,
)
from app.repositories.periods import PeriodRepository
from app.repositories.reconciliations import ReconciliationRepository
from app.repositories.transactions import AccountingAccountRepository, TransactionRepository
from app.schemas.exceptions import (
    ExceptionActivityItem,
    ExceptionActivityResponse,
    ExceptionAssignRequest,
    ExceptionCreateRequest,
    ExceptionNoteRequest,
    ExceptionResponse,
    ExceptionTransitionRequest,
    ExceptionUpdateRequest,
)
from app.security.audit import AuditService
from app.services._fx_governance import assert_client_abac, should_enforce_client_abac
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService

# Mirrors Phase 1 PostgreSQL trigger cv_enforce_exception_transition()
_VALID_EXCEPTION_TRANSITIONS: dict[str, frozenset[str]] = {
    "open": frozenset({"evidence_requested", "reviewed", "escalated", "dismissed"}),
    "evidence_requested": frozenset({"open", "reviewed", "escalated", "dismissed"}),
    "reviewed": frozenset({"approved", "escalated", "evidence_requested", "dismissed"}),
    "escalated": frozenset({"reviewed", "approved", "resolved", "dismissed"}),
    "approved": frozenset({"resolved"}),
    "resolved": frozenset(),
    "dismissed": frozenset(),
}


class ExceptionService:
    """Orchestrates exception workflows, assignment, evidence/notes, and audit history."""

    def __init__(self, *, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def create_exception(
        self,
        ctx: AuthContext,
        payload: ExceptionCreateRequest,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[ExceptionResponse, bool]:
        AuthorizationService.authorize(ctx, required_permission="exceptions:investigate")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        idem_key = (
            validate_idempotency_key(idempotency_key)
            if idempotency_key is not None
            else None
        )
        req_hash = canonical_request_hash(payload.model_dump(mode="json"))

        try:
            with tenant_session(self._session_factory, firm_id) as ts:
                idem_repo = IdempotencyRepository(ts, firm_id)
                if idem_key is not None:
                    replay = idem_repo.check_or_raise_conflict(
                        operation="exceptions.create",
                        idempotency_key=idem_key,
                        request_hash=req_hash,
                    )
                    if replay is not None:
                        return ExceptionResponse.model_validate(replay.response_payload), False

                client = ClientRepository(ts, firm_id).get_by_id(payload.client_id)
                if client is None or client.status == "archived":
                    raise ConflictError("Client is missing or archived")
                assert_client_abac(ts, ctx, firm_id, client.id, require_write=True)

                period = PeriodRepository(ts, firm_id).get_by_id(payload.period_id)
                if period is None or period.client_id != payload.client_id:
                    raise ValidationError("period_id must belong to the specified client")

                if payload.financial_account_id is not None:
                    fa = AccountingAccountRepository(ts, firm_id).get_financial_account_by_id(
                        payload.financial_account_id
                    )
                    if fa is None or fa.client_id != payload.client_id:
                        raise ValidationError("financial_account_id must belong to client")

                if payload.transaction_id is not None:
                    tx = TransactionRepository(ts, firm_id).get_by_id(payload.transaction_id)
                    if tx is None or tx.client_id != payload.client_id:
                        raise ValidationError("transaction_id must belong to client")

                if payload.reconciliation_match_id is not None:
                    match = ReconciliationRepository(ts, firm_id).get_match_by_id(
                        payload.reconciliation_match_id
                    )
                    if match is None or match.client_id != payload.client_id:
                        raise ValidationError("reconciliation_match_id must belong to client")

                exc = ExceptionRepository(ts, firm_id).create(
                    client_id=payload.client_id,
                    period_id=payload.period_id,
                    financial_account_id=payload.financial_account_id,
                    reconciliation_match_id=payload.reconciliation_match_id,
                    transaction_id=payload.transaction_id,
                    exception_ref=payload.exception_ref,
                    title=payload.title,
                    flagged_reason=payload.flagged_reason,
                    required_action=payload.required_action,
                    classification=payload.classification,
                    severity=payload.severity,
                    materiality=payload.materiality,
                    impact_amount=payload.impact_amount,
                    currency=payload.currency,
                )
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="exception.created",
                    entity_type="exception",
                    entity_id=exc.id,
                    new_state_ref={
                        "exception_ref": exc.exception_ref,
                        "severity": exc.severity,
                        "status": exc.status,
                        "impact_amount": str(exc.impact_amount),
                    },
                )
                resp = ExceptionResponse.model_validate(exc)
                if idem_key is not None:
                    idem_repo.save_record(
                        operation="exceptions.create",
                        idempotency_key=idem_key,
                        request_hash=req_hash,
                        resource_type="exception",
                        resource_id=exc.id,
                        status_code=201,
                        response_payload=resp.model_dump(mode="json"),
                    )
                return resp, True
        except IntegrityError as exc:
            raise ConflictError("Exception reference already exists in this firm") from exc

    def get_exception(
        self, ctx: AuthContext, *, exception_id: uuid.UUID
    ) -> ExceptionResponse:
        AuthorizationService.authorize(ctx, required_permission="exceptions:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            exc = ExceptionRepository(ts, firm_id).get_by_id(exception_id)
            if exc is None:
                raise NotFoundError("Exception was not found")
            assert_client_abac(ts, ctx, firm_id, exc.client_id, require_write=False)
            return ExceptionResponse.model_validate(exc)

    def list_exceptions(
        self,
        ctx: AuthContext,
        *,
        offset: int,
        limit: int,
        client_id: uuid.UUID | None = None,
        period_id: uuid.UUID | None = None,
        severity: str | None = None,
        classification: str | None = None,
        status: str | None = None,
        sort_by: str = "ageing_started_at",
        sort_order: str = "desc",
    ) -> tuple[list[ExceptionResponse], int]:
        AuthorizationService.authorize(ctx, required_permission="exceptions:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            enforce_abac = should_enforce_client_abac(ts, ctx, firm_id)
            if client_id is not None:
                assert_client_abac(ts, ctx, firm_id, client_id, require_write=False)
            items, total = ExceptionRepository(ts, firm_id).list_paginated(
                offset=offset,
                limit=limit,
                client_id=client_id,
                period_id=period_id,
                severity=severity,
                classification=classification,
                status=status,
                sort_by=sort_by,
                sort_order=sort_order,
                enforce_client_grants=enforce_abac,
                actor_membership_id=ctx.active_membership_id,
            )
            return [ExceptionResponse.model_validate(e) for e in items], total

    def update_exception(
        self,
        ctx: AuthContext,
        *,
        exception_id: uuid.UUID,
        payload: ExceptionUpdateRequest,
    ) -> ExceptionResponse:
        AuthorizationService.authorize(ctx, required_permission="exceptions:investigate")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            exc = ExceptionRepository(ts, firm_id).get_by_id(
                exception_id, for_update=True
            )
            if exc is None:
                raise NotFoundError("Exception was not found")
            assert_client_abac(ts, ctx, firm_id, exc.client_id, require_write=True)
            if exc.status in ("resolved", "dismissed"):
                raise ConflictError("Terminal exception cannot be modified")
            if exc.version != payload.version:
                raise ConflictError("Exception version conflict")

            if payload.title is not None:
                exc.title = payload.title.strip()
            if payload.flagged_reason is not None:
                exc.flagged_reason = payload.flagged_reason.strip()
            if payload.required_action is not None:
                exc.required_action = payload.required_action.strip()
            if payload.classification is not None:
                exc.classification = payload.classification
            if payload.severity is not None:
                exc.severity = payload.severity
            if payload.materiality is not None:
                exc.materiality = payload.materiality
            ts.flush()
            ts.refresh(exc)

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="exception.updated",
                entity_type="exception",
                entity_id=exc.id,
                new_state_ref={
                    "classification": exc.classification,
                    "severity": exc.severity,
                    "version": exc.version,
                },
            )
            return ExceptionResponse.model_validate(exc)

    def assign_exception(
        self,
        ctx: AuthContext,
        *,
        exception_id: uuid.UUID,
        payload: ExceptionAssignRequest,
    ) -> ExceptionResponse:
        AuthorizationService.authorize(ctx, required_permission="exceptions:assign")
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = ExceptionRepository(ts, firm_id)
            exc = repo.get_by_id(exception_id, for_update=True)
            if exc is None:
                raise NotFoundError("Exception was not found")
            assert_client_abac(ts, ctx, firm_id, exc.client_id, require_write=True)
            if exc.status in ("resolved", "dismissed"):
                raise ConflictError("Cannot assign a terminal exception")
            if exc.version != payload.version:
                raise ConflictError("Exception version conflict")

            if payload.assignee_membership_id is not None:
                assignee = RbacRepository.get_membership_by_id(
                    ts, firm_id=firm_id, membership_id=payload.assignee_membership_id
                )
                if assignee is None or assignee.status != "active":
                    raise ValidationError("Assignee must be an active member of this firm")

            prev_assignee = exc.assignee_membership_id
            exc.assignee_membership_id = payload.assignee_membership_id
            repo.add_assignment(
                exception_id=exc.id,
                assigned_to_membership_id=payload.assignee_membership_id,
                assigned_by_membership_id=ctx.active_membership_id,
                reason=payload.reason,
            )
            ts.flush()
            ts.refresh(exc)

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="exception.assigned",
                entity_type="exception",
                entity_id=exc.id,
                previous_state_ref={
                    "assignee_membership_id": str(prev_assignee) if prev_assignee else None
                },
                new_state_ref={
                    "assignee_membership_id": (
                        str(exc.assignee_membership_id)
                        if exc.assignee_membership_id
                        else None
                    ),
                    "version": exc.version,
                },
            )
            return ExceptionResponse.model_validate(exc)

    def transition_exception(
        self,
        ctx: AuthContext,
        *,
        exception_id: uuid.UUID,
        payload: ExceptionTransitionRequest,
    ) -> ExceptionResponse:
        target = payload.target_status
        if target == "reviewed":
            AuthorizationService.authorize(ctx, required_permission="exceptions:review")
        elif target in ("approved", "resolved", "dismissed"):
            AuthorizationService.authorize(ctx, required_permission="exceptions:approve")
        else:
            AuthorizationService.authorize_any(
                ctx,
                required_permissions=(
                    "exceptions:investigate",
                    "exceptions:review",
                    "exceptions:approve",
                ),
            )

        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = ExceptionRepository(ts, firm_id)
            exc = repo.get_by_id(exception_id, for_update=True)
            if exc is None:
                raise NotFoundError("Exception was not found")
            assert_client_abac(ts, ctx, firm_id, exc.client_id, require_write=True)
            if exc.version != payload.version:
                raise ConflictError("Exception version conflict")

            allowed = _VALID_EXCEPTION_TRANSITIONS.get(exc.status, frozenset())
            if target not in allowed:
                raise ConflictError(
                    f"Invalid exception transition from '{exc.status}' to '{target}'"
                )

            if target == "resolved" and (
                not payload.resolution_notes or not payload.resolution_notes.strip()
            ):
                raise ValidationError(
                    "resolution_notes are required when resolving an exception"
                )

            prev_status = exc.status
            exc.status = target
            if payload.resolution_notes and payload.resolution_notes.strip():
                repo.add_comment(
                    exception_id=exc.id,
                    author_membership_id=ctx.active_membership_id,
                    body=payload.resolution_notes,
                )
            ts.flush()
            ts.refresh(exc)

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action=f"exception.transition.{target}",
                entity_type="exception",
                entity_id=exc.id,
                previous_state_ref={"status": prev_status},
                new_state_ref={"status": target, "version": exc.version},
            )
            return ExceptionResponse.model_validate(exc)

    def add_note(
        self,
        ctx: AuthContext,
        *,
        exception_id: uuid.UUID,
        payload: ExceptionNoteRequest,
    ) -> ExceptionActivityResponse:
        AuthorizationService.authorize(ctx, required_permission="exceptions:investigate")
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = ExceptionRepository(ts, firm_id)
            exc = repo.get_by_id(exception_id)
            if exc is None:
                raise NotFoundError("Exception was not found")
            assert_client_abac(ts, ctx, firm_id, exc.client_id, require_write=True)
            repo.add_comment(
                exception_id=exc.id,
                author_membership_id=ctx.active_membership_id,
                body=payload.body,
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="exception.note_added",
                entity_type="exception",
                entity_id=exc.id,
            )
        return self.get_activity_history(ctx, exception_id=exception_id)

    def get_activity_history(
        self, ctx: AuthContext, *, exception_id: uuid.UUID
    ) -> ExceptionActivityResponse:
        AuthorizationService.authorize(ctx, required_permission="exceptions:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = ExceptionRepository(ts, firm_id)
            exc = repo.get_by_id(exception_id)
            if exc is None:
                raise NotFoundError("Exception was not found")
            assert_client_abac(ts, ctx, firm_id, exc.client_id, require_write=False)
            assignments, comments, evidence, audits = repo.get_activity_history(exc.id)

            items: list[ExceptionActivityItem] = []
            for a in assignments:
                items.append(
                    ExceptionActivityItem(
                        activity_type="assignment",
                        occurred_at=a.assigned_at,
                        actor_membership_id=a.assigned_by_membership_id,
                        summary="Assigned exception ownership",
                        metadata={
                            "assigned_to_membership_id": (
                                str(a.assigned_to_membership_id)
                                if a.assigned_to_membership_id
                                else None
                            ),
                            "reason": a.reason,
                        },
                    )
                )
            for c in comments:
                items.append(
                    ExceptionActivityItem(
                        activity_type="note",
                        occurred_at=c.created_at,
                        actor_membership_id=c.author_membership_id,
                        summary=c.body,
                    )
                )
            for ev in evidence:
                items.append(
                    ExceptionActivityItem(
                        activity_type="evidence",
                        occurred_at=ev.created_at,
                        actor_membership_id=ev.linked_by_membership_id,
                        summary="Linked supporting document",
                        metadata={"document_id": str(ev.document_id)},
                    )
                )
            for au in audits:
                items.append(
                    ExceptionActivityItem(
                        activity_type="audit",
                        occurred_at=au.occurred_at,
                        actor_membership_id=au.actor_membership_id,
                        summary=au.action,
                        metadata=au.new_state_ref or {},
                    )
                )

            items.sort(key=lambda item: item.occurred_at)
            return ExceptionActivityResponse(exception_id=exc.id, items=items)
