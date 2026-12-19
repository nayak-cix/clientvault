"""Financial Period Management application service (Domain B)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import ConflictError, NotFoundError, PolicyViolationError
from app.db.models.fx_accounting import FxRevaluationRun
from app.db.session import tenant_session
from app.repositories.clients import ClientRepository
from app.repositories.fx_policy import FxPolicyRepository
from app.repositories.idempotency import (
    IdempotencyRepository,
    canonical_request_hash,
    validate_idempotency_key,
)
from app.repositories.periods import PeriodRepository
from app.services.fx_revaluation_service import FxRevaluationService
from app.schemas.periods import (
    PeriodCloseRequest,
    PeriodCreateRequest,
    PeriodReopenRequest,
    PeriodResponse,
    PeriodUpdateRequest,
)
from app.security.audit import AuditService
from app.services._fx_governance import assert_client_abac, should_enforce_client_abac
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService


class PeriodService:
    """Orchestrates accounting period creation, overlap protection, close, and reopen."""

    def __init__(self, *, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def create_period(
        self,
        ctx: AuthContext,
        payload: PeriodCreateRequest,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[PeriodResponse, bool]:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:run")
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
                        operation="periods.create",
                        idempotency_key=idem_key,
                        request_hash=req_hash,
                    )
                    if replay is not None:
                        return PeriodResponse.model_validate(replay.response_payload), False

                # Serialize concurrent period creation per client to prevent overlap races
                client = ClientRepository(ts, firm_id).get_by_id(
                    payload.client_id, for_update=True
                )
                if client is None:
                    raise NotFoundError("Client was not found")
                assert_client_abac(ts, ctx, firm_id, client.id, require_write=True)
                if client.status in ("archived", "inactive"):
                    raise ConflictError(
                        "Cannot create accounting periods for inactive or archived clients"
                    )

                repo = PeriodRepository(ts, firm_id)
                if not repo.allow_overlapping_periods():
                    overlap = repo.find_overlapping(
                        client_id=payload.client_id,
                        start_date=payload.start_date,
                        end_date=payload.end_date,
                    )
                    if overlap is not None:
                        raise ConflictError(
                            "Accounting period overlaps an existing period for this client"
                        )

                period = repo.create(
                    client_id=payload.client_id,
                    period_code=payload.period_code,
                    period_name=payload.period_name,
                    start_date=payload.start_date,
                    end_date=payload.end_date,
                )
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="period.created",
                    entity_type="accounting_period",
                    entity_id=period.id,
                    new_state_ref={
                        "client_id": str(period.client_id),
                        "period_code": period.period_code,
                        "close_status": period.close_status,
                    },
                )
                resp = PeriodResponse.model_validate(period)
                if idem_key is not None:
                    idem_repo.save_record(
                        operation="periods.create",
                        idempotency_key=idem_key,
                        request_hash=req_hash,
                        resource_type="accounting_period",
                        resource_id=period.id,
                        status_code=201,
                        response_payload=resp.model_dump(mode="json"),
                    )
                return resp, True
        except IntegrityError as exc:
            raise ConflictError("Period code already exists for this client") from exc

    def get_period(self, ctx: AuthContext, *, period_id: uuid.UUID) -> PeriodResponse:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            period = PeriodRepository(ts, firm_id).get_by_id(period_id)
            if period is None:
                raise NotFoundError("Accounting period was not found")
            assert_client_abac(ts, ctx, firm_id, period.client_id, require_write=False)
            return PeriodResponse.model_validate(period)

    def list_periods(
        self,
        ctx: AuthContext,
        *,
        offset: int,
        limit: int,
        client_id: uuid.UUID | None = None,
        close_status: str | None = None,
        sort_by: str = "start_date",
        sort_order: str = "desc",
    ) -> tuple[list[PeriodResponse], int]:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            enforce_abac = should_enforce_client_abac(ts, ctx, firm_id)
            if client_id is not None:
                assert_client_abac(ts, ctx, firm_id, client_id, require_write=False)
            items, total = PeriodRepository(ts, firm_id).list_paginated(
                offset=offset,
                limit=limit,
                client_id=client_id,
                close_status=close_status,
                sort_by=sort_by,
                sort_order=sort_order,
                enforce_client_grants=enforce_abac,
                actor_membership_id=ctx.active_membership_id,
            )
            return [PeriodResponse.model_validate(p) for p in items], total

    def update_period(
        self,
        ctx: AuthContext,
        *,
        period_id: uuid.UUID,
        payload: PeriodUpdateRequest,
    ) -> PeriodResponse:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:run")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = PeriodRepository(ts, firm_id)
            period = repo.get_by_id(period_id, for_update=True)
            if period is None:
                raise NotFoundError("Accounting period was not found")
            assert_client_abac(ts, ctx, firm_id, period.client_id, require_write=True)
            if period.close_status == "closed":
                raise ConflictError("Closed accounting period cannot be modified")
            if period.version != payload.version:
                raise ConflictError("Accounting period version conflict")

            prev = {
                "period_name": period.period_name,
                "close_status": period.close_status,
                "close_progress_pct": str(period.close_progress_pct),
            }
            if payload.period_name is not None:
                period.period_name = payload.period_name.strip()
            if payload.close_status is not None:
                period.close_status = payload.close_status
            if payload.close_progress_pct is not None:
                period.close_progress_pct = payload.close_progress_pct
            ts.flush()
            ts.refresh(period)

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="period.updated",
                entity_type="accounting_period",
                entity_id=period.id,
                previous_state_ref=prev,
                new_state_ref={
                    "period_name": period.period_name,
                    "close_status": period.close_status,
                    "close_progress_pct": str(period.close_progress_pct),
                    "version": period.version,
                },
            )
            return PeriodResponse.model_validate(period)

    def close_period(
        self,
        ctx: AuthContext,
        *,
        period_id: uuid.UUID,
        payload: PeriodCloseRequest,
    ) -> PeriodResponse:
        AuthorizationService.authorize(ctx, required_permission="close:signoff")
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            period = PeriodRepository(ts, firm_id).get_by_id(period_id, for_update=True)
            if period is None:
                raise NotFoundError("Accounting period was not found")
            assert_client_abac(ts, ctx, firm_id, period.client_id, require_write=True)
            if period.close_status == "closed":
                raise ConflictError("Accounting period is already closed")
            if period.version != payload.version:
                raise ConflictError("Accounting period version conflict")

            # D9: Policy-gated period-close FX revaluation readiness check
            client = ClientRepository(ts, firm_id).get_by_id(period.client_id)
            policy = FxPolicyRepository(ts, firm_id).get_effective_policy(period.client_id)
            require_reval = policy.require_revaluation_before_close if policy is not None else False
            fx_close_warning: str | None = None
            if client is not None:
                revaluable, unclassified = FxRevaluationService.find_open_foreign_monetary_balances(
                    ts,
                    firm_id=firm_id,
                    client_id=period.client_id,
                    as_of_date=period.end_date,
                    functional_currency=client.functional_currency,
                )
                if revaluable or unclassified:
                    posted_reval = ts.execute(
                        select(FxRevaluationRun.id).where(
                            FxRevaluationRun.firm_id == firm_id,
                            FxRevaluationRun.client_id == period.client_id,
                            FxRevaluationRun.period_id == period.id,
                            FxRevaluationRun.valuation_date == period.end_date,
                            FxRevaluationRun.status == "posted",
                        )
                    ).scalars().first()
                    if posted_reval is None:
                        if require_reval:
                            raise PolicyViolationError(
                                f"Cannot close period '{period.period_code}': open foreign-currency monetary balances "
                                "or unclassified foreign accounts exist without a posted period-end FX revaluation run "
                                f"as of {period.end_date.isoformat()} (entity policy require_revaluation_before_close=true)."
                            )
                        fx_close_warning = (
                            f"Closed with {len(revaluable)} un-revalued foreign monetary balance(s) "
                            f"and {len(unclassified)} unclassified foreign account(s)"
                        )

            prev_status = period.close_status
            period.close_status = "closed"
            period.close_progress_pct = payload.close_progress_pct
            period.closed_by_membership_id = ctx.active_membership_id
            period.closed_at = datetime.now(timezone.utc)
            ts.flush()
            ts.refresh(period)

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "partner_approver",
                action="period.closed",
                entity_type="accounting_period",
                entity_id=period.id,
                previous_state_ref={"close_status": prev_status},
                new_state_ref={
                    "close_status": "closed",
                    "version": period.version,
                    "require_revaluation_before_close": require_reval,
                    **({"fx_close_warning": fx_close_warning} if fx_close_warning else {}),
                },
            )
            return PeriodResponse.model_validate(period)

    def reopen_period(
        self,
        ctx: AuthContext,
        *,
        period_id: uuid.UUID,
        payload: PeriodReopenRequest,
    ) -> PeriodResponse:
        AuthorizationService.authorize(ctx, required_permission="close:signoff")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            period = PeriodRepository(ts, firm_id).get_by_id(period_id, for_update=True)
            if period is None:
                raise NotFoundError("Accounting period was not found")
            assert_client_abac(ts, ctx, firm_id, period.client_id, require_write=True)
            if period.close_status != "closed":
                raise ConflictError("Only closed accounting periods can be reopened")
            if period.version != payload.version:
                raise ConflictError("Accounting period version conflict")

            period.close_status = "reopened"
            period.reopened_reason = payload.reopened_reason.strip()
            ts.flush()
            ts.refresh(period)

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "partner_approver",
                action="period.reopened",
                entity_type="accounting_period",
                entity_id=period.id,
                previous_state_ref={"close_status": "closed"},
                new_state_ref={
                    "close_status": "reopened",
                    "reopened_reason": period.reopened_reason,
                    "version": period.version,
                },
            )
            return PeriodResponse.model_validate(period)
