"""Reconciliation Foundation application service (Domain F)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.db.session import tenant_session
from app.repositories.clients import ClientRepository
from app.repositories.idempotency import canonical_request_hash
from app.repositories.periods import PeriodRepository
from app.repositories.reconciliations import ReconciliationRepository
from app.repositories.transactions import AccountingAccountRepository, TransactionRepository
from app.schemas.reconciliations import (
    ReconciliationMatchCreateRequest,
    ReconciliationMatchResponse,
    ReconciliationRunCreateRequest,
    ReconciliationRunResponse,
    ReconciliationRunStatusRequest,
)
from app.security.audit import AuditService
from app.services._fx_governance import assert_client_abac, should_enforce_client_abac
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService

_VALID_RUN_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"running", "failed"}),
    "running": frozenset({"completed", "failed"}),
    "completed": frozenset(),
    "failed": frozenset(),
}


class ReconciliationService:
    """Orchestrates reconciliation runs and manual/recorded match registrations."""

    def __init__(self, *, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def create_run(
        self, ctx: AuthContext, payload: ReconciliationRunCreateRequest
    ) -> tuple[ReconciliationRunResponse, bool]:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:run")
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        req_hash = canonical_request_hash(
            {
                "client_id": str(payload.client_id),
                "period_id": str(payload.period_id),
                "financial_account_id": str(payload.financial_account_id),
                "idempotency_key": payload.idempotency_key.strip(),
                "currency": payload.currency,
                "total_source_amount": f"{payload.total_source_amount:.4f}",
                "total_ledger_amount": f"{payload.total_ledger_amount:.4f}",
            }
        )

        try:
            with tenant_session(self._session_factory, firm_id) as ts:
                repo = ReconciliationRepository(ts, firm_id)
                existing = repo.get_run_by_idempotency_key(payload.idempotency_key.strip())
                if existing is not None:
                    existing_hash = canonical_request_hash(
                        {
                            "client_id": str(existing.client_id),
                            "period_id": str(existing.period_id),
                            "financial_account_id": str(existing.financial_account_id),
                            "idempotency_key": existing.idempotency_key,
                            "currency": existing.currency,
                            "total_source_amount": f"{existing.total_source_amount:.4f}",
                            "total_ledger_amount": f"{existing.total_ledger_amount:.4f}",
                        }
                    )
                    if existing_hash == req_hash:
                        return ReconciliationRunResponse.model_validate(existing), False
                    raise ConflictError(
                        "Reconciliation idempotency_key already used for a different payload"
                    )

                client = ClientRepository(ts, firm_id).get_by_id(payload.client_id)
                if client is None or client.status in ("archived", "inactive"):
                    raise ConflictError("Client is missing, inactive, or archived")
                assert_client_abac(ts, ctx, firm_id, client.id, require_write=True)

                period = PeriodRepository(ts, firm_id).get_by_id(payload.period_id)
                if period is None or period.client_id != payload.client_id:
                    raise ValidationError("period_id must belong to the specified client")
                if period.close_status == "closed":
                    raise ConflictError("Cannot create reconciliation runs in a closed period")

                fa = AccountingAccountRepository(ts, firm_id).get_financial_account_by_id(
                    payload.financial_account_id
                )
                if fa is None or fa.client_id != payload.client_id:
                    raise ValidationError(
                        "financial_account_id must belong to the specified client"
                    )
                if fa.currency != payload.currency:
                    raise ValidationError(
                        "Reconciliation currency must match financial account currency"
                    )

                run = repo.create_run(
                    client_id=payload.client_id,
                    period_id=payload.period_id,
                    financial_account_id=payload.financial_account_id,
                    idempotency_key=payload.idempotency_key,
                    initiated_by_membership_id=ctx.active_membership_id,
                    currency=payload.currency,
                    total_source_amount=payload.total_source_amount,
                    total_ledger_amount=payload.total_ledger_amount,
                )
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="reconciliation.run_created",
                    entity_type="reconciliation_run",
                    entity_id=run.id,
                    new_state_ref={
                        "client_id": str(run.client_id),
                        "period_id": str(run.period_id),
                        "run_status": run.run_status,
                        "net_variance_amount": str(run.net_variance_amount),
                    },
                )
                return ReconciliationRunResponse.model_validate(run), True
        except IntegrityError as exc:
            raise ConflictError("Duplicate reconciliation run idempotency_key") from exc

    def get_run(
        self, ctx: AuthContext, *, run_id: uuid.UUID
    ) -> ReconciliationRunResponse:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            run = ReconciliationRepository(ts, firm_id).get_run_by_id(run_id)
            if run is None:
                raise NotFoundError("Reconciliation run was not found")
            assert_client_abac(ts, ctx, firm_id, run.client_id, require_write=False)
            return ReconciliationRunResponse.model_validate(run)

    def list_runs(
        self,
        ctx: AuthContext,
        *,
        offset: int,
        limit: int,
        client_id: uuid.UUID | None = None,
        period_id: uuid.UUID | None = None,
        run_status: str | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
    ) -> tuple[list[ReconciliationRunResponse], int]:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            enforce_abac = should_enforce_client_abac(ts, ctx, firm_id)
            if client_id is not None:
                assert_client_abac(ts, ctx, firm_id, client_id, require_write=False)
            items, total = ReconciliationRepository(ts, firm_id).list_runs_paginated(
                offset=offset,
                limit=limit,
                client_id=client_id,
                period_id=period_id,
                run_status=run_status,
                sort_by=sort_by,
                sort_order=sort_order,
                enforce_client_grants=enforce_abac,
                actor_membership_id=ctx.active_membership_id,
            )
            return [ReconciliationRunResponse.model_validate(r) for r in items], total

    def update_run_status(
        self,
        ctx: AuthContext,
        *,
        run_id: uuid.UUID,
        payload: ReconciliationRunStatusRequest,
    ) -> ReconciliationRunResponse:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:run")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = ReconciliationRepository(ts, firm_id)
            run = repo.get_run_by_id(run_id, for_update=True)
            if run is None:
                raise NotFoundError("Reconciliation run was not found")
            assert_client_abac(ts, ctx, firm_id, run.client_id, require_write=True)
            if run.version != payload.version:
                raise ConflictError("Reconciliation run version conflict")

            allowed = _VALID_RUN_TRANSITIONS.get(run.run_status, frozenset())
            if payload.run_status not in allowed:
                raise ConflictError(
                    f"Invalid reconciliation run transition from '{run.run_status}' to '{payload.run_status}'"
                )

            now = datetime.now(timezone.utc)
            prev_status = run.run_status
            run.run_status = payload.run_status
            if payload.run_status == "running":
                run.started_at = now
            elif payload.run_status in ("completed", "failed"):
                if run.started_at is None:
                    run.started_at = now
                run.completed_at = now
                if payload.run_status == "completed":
                    fa = AccountingAccountRepository(
                        ts, firm_id
                    ).get_financial_account_by_id(run.financial_account_id)
                    if fa is not None:
                        fa.last_reconciled_at = now
            run.version += 1
            ts.flush()

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action=f"reconciliation.run_{payload.run_status}",
                entity_type="reconciliation_run",
                entity_id=run.id,
                previous_state_ref={"run_status": prev_status},
                new_state_ref={"run_status": run.run_status, "version": run.version},
            )
            return ReconciliationRunResponse.model_validate(run)

    def register_match(
        self,
        ctx: AuthContext,
        *,
        run_id: uuid.UUID,
        payload: ReconciliationMatchCreateRequest,
    ) -> ReconciliationMatchResponse:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:run")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = ReconciliationRepository(ts, firm_id)
            run = repo.get_run_by_id(run_id, for_update=True)
            if run is None:
                raise NotFoundError("Reconciliation run was not found")
            assert_client_abac(ts, ctx, firm_id, run.client_id, require_write=True)
            if run.run_status in ("completed", "failed"):
                raise ConflictError("Cannot add matches to a finalized reconciliation run")
            if payload.currency != run.currency:
                raise ValidationError("Match currency must match reconciliation run currency")

            tx_repo = TransactionRepository(ts, firm_id)
            tx = None
            if payload.source_transaction_id is not None:
                tx = tx_repo.get_by_id(payload.source_transaction_id, for_update=True)
                if tx is None:
                    raise NotFoundError("Source transaction was not found")
                if tx.client_id != run.client_id or tx.period_id != run.period_id:
                    raise ValidationError(
                        "Source transaction must belong to the run's client and period"
                    )

            if payload.ledger_entry_id is not None:
                le = tx_repo.get_ledger_entry_by_id(payload.ledger_entry_id)
                if le is None:
                    raise NotFoundError("Ledger entry was not found")
                if le.client_id != run.client_id or le.period_id != run.period_id:
                    raise ValidationError(
                        "Ledger entry must belong to the run's client and period"
                    )

            match = repo.create_match(
                reconciliation_run_id=run.id,
                client_id=run.client_id,
                period_id=run.period_id,
                source_transaction_id=payload.source_transaction_id,
                ledger_entry_id=payload.ledger_entry_id,
                match_status=payload.match_status,
                matched_amount=payload.matched_amount,
                variance_amount=payload.variance_amount,
                currency=payload.currency,
                matching_rationale=payload.matching_rationale,
            )

            if tx is not None and payload.match_status == "matched" and tx.status == "posted":
                tx.status = "reconciled"

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="reconciliation.match_recorded",
                entity_type="reconciliation_match",
                entity_id=match.id,
                new_state_ref={
                    "reconciliation_run_id": str(run.id),
                    "match_status": match.match_status,
                    "matched_amount": str(match.matched_amount),
                    "variance_amount": str(match.variance_amount),
                },
            )
            return ReconciliationMatchResponse.model_validate(match)

    def list_matches(
        self,
        ctx: AuthContext,
        *,
        run_id: uuid.UUID,
        match_status: str | None = None,
    ) -> list[ReconciliationMatchResponse]:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = ReconciliationRepository(ts, firm_id)
            run = repo.get_run_by_id(run_id)
            if run is None:
                raise NotFoundError("Reconciliation run was not found")
            assert_client_abac(ts, ctx, firm_id, run.client_id, require_write=False)
            matches = repo.list_matches_for_run(run.id, match_status=match_status)
            return [ReconciliationMatchResponse.model_validate(m) for m in matches]
