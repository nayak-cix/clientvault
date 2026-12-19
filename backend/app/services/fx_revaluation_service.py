"""MC-02B Phase 4: Period-end monetary FX remeasurement (revaluation) & optional period-start reversal."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import AppSettings
from app.core.currencies import quantize_for_currency
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PolicyViolationError,
    ValidationError,
)
from app.db.models.accounting import ChartOfAccount, JournalEntry, LedgerEntry
from app.db.models.fx_accounting import FxRevaluationLine, FxRevaluationRun
from app.db.models.operations import ApprovalDecision
from app.db.session import tenant_session
from app.repositories.clients import ClientRepository
from app.repositories.fx import FxRepository
from app.repositories.fx_policy import FxPolicyRepository
from app.repositories.idempotency import (
    IdempotencyRepository,
    canonical_request_hash,
    validate_idempotency_key,
)
from app.repositories.journals import JournalRepository
from app.repositories.periods import PeriodRepository
from app.schemas.fx_accounting import (
    FxRevaluationApproveRequest,
    FxRevaluationCreateRequest,
    FxRevaluationLineResponse,
    FxRevaluationReverseRequest,
    FxRevaluationRunResponse,
)
from app.security.audit import AuditService
from app.services._fx_governance import (
    acquire_advisory_lock,
    assert_client_abac,
    require_firm_context,
    rounding_mode_from_policy,
)
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService
from app.services.fx_service import FxConversionService

_IDENTITY_RATE = Decimal("1.000000000000")


class FxRevaluationService:
    """Tenant-isolated, ABAC-enforced IAS 21.23(a) monetary-item closing-rate revaluation engine."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        settings: AppSettings | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings

    @staticmethod
    def _to_response(run: FxRevaluationRun, lines: list[FxRevaluationLine]) -> FxRevaluationRunResponse:
        resp = FxRevaluationRunResponse.model_validate(run)
        resp.lines = [FxRevaluationLineResponse.model_validate(ln) for ln in lines]
        return resp

    @staticmethod
    def find_open_foreign_monetary_balances(
        session: Session,
        *,
        firm_id: uuid.UUID,
        client_id: uuid.UUID,
        as_of_date: date,
        functional_currency: str,
    ) -> tuple[list[tuple[ChartOfAccount, str, Decimal, Decimal]], list[ChartOfAccount]]:
        """Return (revaluable_open_balances, unclassified_foreign_accounts).

        Each revaluable tuple is (coa, foreign_currency, signed_tx_balance, signed_carrying_functional).
        Debit-positive sign convention: balance = SUM(debit - credit).
        """
        rows = session.execute(
            select(
                LedgerEntry.gl_account_id,
                LedgerEntry.transaction_currency,
                func.coalesce(func.sum(LedgerEntry.transaction_debit_amount - LedgerEntry.transaction_credit_amount), 0),
                func.coalesce(func.sum(LedgerEntry.functional_debit_amount - LedgerEntry.functional_credit_amount), 0),
            )
            .where(
                LedgerEntry.firm_id == firm_id,
                LedgerEntry.client_id == client_id,
                LedgerEntry.status == "posted",
                LedgerEntry.entry_date <= as_of_date,
                LedgerEntry.transaction_currency.is_not(None),
                LedgerEntry.transaction_currency != functional_currency,
                LedgerEntry.functional_debit_amount.is_not(None),
                LedgerEntry.functional_credit_amount.is_not(None),
            )
            .group_by(LedgerEntry.gl_account_id, LedgerEntry.transaction_currency)
        ).all()

        revaluable: list[tuple[ChartOfAccount, str, Decimal, Decimal]] = []
        unclassified: list[ChartOfAccount] = []
        seen_unclassified: set[uuid.UUID] = set()

        for gl_account_id, f_ccy, tx_bal, fn_bal in rows:
            tx_bal_dec = Decimal(tx_bal)
            fn_bal_dec = Decimal(fn_bal)
            if tx_bal_dec == Decimal("0"):
                continue
            coa = session.execute(
                select(ChartOfAccount).where(
                    ChartOfAccount.firm_id == firm_id,
                    ChartOfAccount.id == gl_account_id,
                )
            ).scalar_one_or_none()
            if coa is None:
                continue
            if coa.monetary_classification == "unclassified":
                if coa.id not in seen_unclassified:
                    unclassified.append(coa)
                    seen_unclassified.add(coa.id)
                continue
            if coa.monetary_classification == "monetary" and coa.fx_revalue_enabled:
                revaluable.append((coa, str(f_ccy), tx_bal_dec, fn_bal_dec))
        return revaluable, unclassified

    def run_revaluation(
        self,
        ctx: AuthContext,
        payload: FxRevaluationCreateRequest,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[FxRevaluationRunResponse, bool]:
        AuthorizationService.authorize(ctx, required_permission="fx:revalue")
        firm_id, membership_id = require_firm_context(ctx)
        effective_idem = validate_idempotency_key(idempotency_key or payload.idempotency_key)
        req_hash = canonical_request_hash(payload.model_dump(mode="json"))

        try:
            with tenant_session(self._session_factory, firm_id) as ts:
                acquire_advisory_lock(
                    ts, f"clientvault.fx_reval.{firm_id}.{payload.client_id}.{payload.period_id}"
                )
                idem_repo = IdempotencyRepository(ts, firm_id)
                replay = idem_repo.check_or_raise_conflict(
                    operation="fx.run_revaluation",
                    idempotency_key=effective_idem,
                    request_hash=req_hash,
                )
                if replay is not None:
                    return FxRevaluationRunResponse.model_validate(replay.response_payload), False

                client = ClientRepository(ts, firm_id).get_by_id(payload.client_id)
                if client is None or client.status in ("archived", "inactive"):
                    raise NotFoundError("Active client was not found")
                assert_client_abac(
                    ts, ctx, firm_id, client.id, settings=self._settings, require_write=True
                )

                period = PeriodRepository(ts, firm_id).get_by_id(payload.period_id)
                if period is None or period.client_id != client.id:
                    raise ValidationError("period_id must exist and belong to the specified client")
                if period.close_status == "closed":
                    raise ConflictError("Cannot run FX revaluation in a closed accounting period")

                # IAS21-AUD-005: Prevent stacking multiple unposted revaluation runs for the same client/period
                pending_run = ts.execute(
                    select(FxRevaluationRun.id).where(
                        FxRevaluationRun.firm_id == firm_id,
                        FxRevaluationRun.client_id == client.id,
                        FxRevaluationRun.period_id == period.id,
                        FxRevaluationRun.status.in_(("draft", "pending_approval")),
                    )
                ).scalars().first()
                if pending_run is not None:
                    raise ConflictError(
                        f"Pending FX revaluation run {pending_run} already exists for this period; approve or cancel it before starting another run"
                    )

                valuation_date = payload.valuation_date or period.end_date
                if valuation_date < period.start_date or valuation_date > period.end_date:
                    raise ValidationError("valuation_date must fall within the accounting period")
                # IAS21-AUD-004: Reject out-of-order revaluation prior to an already posted revaluation date
                latest_posted_date = ts.execute(
                    select(func.max(FxRevaluationRun.valuation_date)).where(
                        FxRevaluationRun.firm_id == firm_id,
                        FxRevaluationRun.client_id == client.id,
                        FxRevaluationRun.status == "posted",
                    )
                ).scalar_one_or_none()
                if latest_posted_date is not None and valuation_date < latest_posted_date:
                    raise ConflictError(
                        f"Out-of-order FX revaluation denied: valuation_date ({valuation_date.isoformat()}) "
                        f"precedes latest posted revaluation ({latest_posted_date.isoformat()})"
                    )
                closing_as_of = payload.closing_rate_as_of or datetime(
                    valuation_date.year, valuation_date.month, valuation_date.day, 23, 59, 59, tzinfo=timezone.utc
                )

                policy = FxPolicyRepository(ts, firm_id).get_effective_policy(client.id)
                reversal_policy = (
                    policy.revaluation_reversal_policy if policy is not None else "no_reversal_cumulative"
                )
                closing_max_age = (
                    payload.max_age_hours
                    if payload.max_age_hours is not None
                    else (policy.closing_rate_max_age_hours if policy is not None else 24)
                )
                pref_source = (
                    payload.rate_source
                    if payload.rate_source is not None
                    else (policy.preferred_rate_source if policy is not None else None)
                )
                allow_inv = policy.allow_inverse_rates if policy is not None else True
                rounding_mode = rounding_mode_from_policy(
                    policy.rounding_policy if policy is not None else "ROUND_HALF_UP"
                )
                requires_approval = policy.auto_post_requires_approval if policy is not None else True
                unrealized_pnl_gl_id = (
                    policy.default_unrealized_fx_gl_account_id if policy is not None else None
                )
                oci_non_mon_gl_id = (
                    policy.default_oci_non_monetary_gl_account_id if policy is not None else None
                )
                func_cur = client.functional_currency

                revaluable, unclassified = self.find_open_foreign_monetary_balances(
                    ts,
                    firm_id=firm_id,
                    client_id=client.id,
                    as_of_date=valuation_date,
                    functional_currency=func_cur,
                )
                # D3: Block revaluation if any foreign-currency account remains unclassified
                if unclassified:
                    codes = ", ".join(sorted(c.account_code for c in unclassified))
                    raise PolicyViolationError(
                        f"Cannot execute FX revaluation while accounts with foreign-currency balances remain unclassified (D3): {codes}. "
                        "Classify each account as monetary or non_monetary_* before revaluing."
                    )

                fx_repo = FxRepository(ts, firm_id)
                reval_items: list[dict] = []
                net_pnl = Decimal("0.0000")
                net_oci = Decimal("0.0000")

                for coa, f_ccy, signed_tx_bal, signed_fn_bal in revaluable:
                    # Prior posted revaluation lines are included in signed_fn_bal when entry_date <= valuation_date.
                    # Also include prior posted FX revaluation deltas stored on this GL account/currency via ledger_entries
                    # with transaction_currency = f_ccy and transaction_debit/credit = 0? No: ledger_entries requires
                    # single-sided debit>0 XOR credit>0, so we track cumulative posted non-reversed reval delta from fx_revaluation_lines!
                    prior_reval_delta = Decimal("0.0000")
                    if reversal_policy == "no_reversal_cumulative":
                        prior_sum = ts.execute(
                            select(func.coalesce(func.sum(FxRevaluationLine.unrealized_fx_delta), 0))
                            .join(
                                FxRevaluationRun,
                                (FxRevaluationRun.firm_id == FxRevaluationLine.firm_id)
                                & (FxRevaluationRun.id == FxRevaluationLine.revaluation_run_id),
                            )
                            .where(
                                FxRevaluationLine.firm_id == firm_id,
                                FxRevaluationLine.client_id == client.id,
                                FxRevaluationLine.gl_account_id == coa.id,
                                FxRevaluationLine.foreign_currency == f_ccy,
                                FxRevaluationRun.status == "posted",
                                FxRevaluationRun.valuation_date <= valuation_date,
                            )
                        ).scalar_one()
                        prior_reval_delta = Decimal(prior_sum)

                    prior_carrying = quantize_for_currency(
                        signed_fn_bal + prior_reval_delta, func_cur, rounding=rounding_mode
                    )

                    chosen, conv_dir, applied_rate = FxConversionService._select_rate_and_direction(
                        fx_repo,
                        from_currency=f_ccy,
                        to_currency=func_cur,
                        as_of=closing_as_of,
                        rate_source=pref_source,
                        rate_type="closing",
                        allow_inverse=allow_inv,
                        max_age_hours=closing_max_age,
                    )
                    rate_dec = Decimal(chosen.exchange_rate)
                    raw_remeasured = (
                        signed_tx_bal * rate_dec
                        if conv_dir == "direct"
                        else signed_tx_bal / rate_dec
                    )
                    remeasured = quantize_for_currency(
                        raw_remeasured, func_cur, rounding=rounding_mode
                    )
                    delta = quantize_for_currency(
                        remeasured - prior_carrying, func_cur, rounding=rounding_mode
                    )

                    # D5: Default monetary FX to P&L (IAS 21.28); OCI strictly for designated net-investment items (IAS 21.32)
                    oci_or_pnl = "oci" if coa.is_net_investment_item else "pnl"
                    if oci_or_pnl == "pnl":
                        net_pnl += delta
                    else:
                        net_oci += delta

                    reval_items.append(
                        {
                            "coa": coa,
                            "foreign_currency": f_ccy,
                            "foreign_balance_signed": signed_tx_bal,
                            "prior_carrying_functional": prior_carrying,
                            "remeasured_functional": remeasured,
                            "unrealized_fx_delta": delta,
                            "oci_or_pnl": oci_or_pnl,
                            "chosen": chosen,
                            "applied_rate": applied_rate,
                            "conversion_direction": conv_dir,
                        }
                    )

                non_zero_items = [it for it in reval_items if it["unrealized_fx_delta"] != Decimal("0.0000")]
                je_id: uuid.UUID | None = None
                run_status = "draft"
                now = datetime.now(timezone.utc)

                if non_zero_items:
                    if any(it["oci_or_pnl"] == "pnl" for it in non_zero_items) and unrealized_pnl_gl_id is None:
                        raise PolicyViolationError(
                            "default_unrealized_fx_gl_account_id must be configured on entity_fx_policies before running revaluation"
                        )
                    if any(it["oci_or_pnl"] == "oci" for it in non_zero_items) and oci_non_mon_gl_id is None:
                        raise PolicyViolationError(
                            "default_oci_non_monetary_gl_account_id must be configured for net-investment OCI revaluation"
                        )

                    j_repo = JournalRepository(ts, firm_id)
                    total_dr = sum(
                        (abs(it["unrealized_fx_delta"]) for it in non_zero_items),
                        Decimal("0.0000"),
                    )
                    je_status = "draft" if requires_approval else "posted"
                    run_status = "pending_approval" if requires_approval else "posted"
                    je = j_repo.create_journal(
                        client_id=client.id,
                        period_id=period.id,
                        journal_ref=f"FXREV-{period.period_code}-{uuid.uuid4().hex[:6]}",
                        idempotency_key=f"fxrev-je-{effective_idem}",
                        entry_kind="revaluation",
                        entry_date=valuation_date,
                        description=payload.description or f"Period-end FX monetary revaluation as of {valuation_date.isoformat()}",
                        functional_currency=func_cur,
                        total_functional_debit=total_dr,
                        total_functional_credit=total_dr,
                        requires_approval=requires_approval,
                        is_legacy_single_sided=False,
                        created_by_membership_id=membership_id,
                        approved_by_membership_id=None if requires_approval else membership_id,
                        approval_rationale=None if requires_approval else "Auto-posted per entity FX policy",
                        posted_at=None if requires_approval else now,
                        status=je_status,
                    )
                    line_no = 1
                    for it in non_zero_items:
                        delta = it["unrealized_fx_delta"]
                        abs_delta = abs(delta)
                        chosen = it["chosen"]
                        coa = it["coa"]
                        offset_gl_id = oci_non_mon_gl_id if it["oci_or_pnl"] == "oci" else unrealized_pnl_gl_id
                        assert offset_gl_id is not None

                        # Monetary asset/liability adjustment line (debit-positive sign convention)
                        j_repo.add_line(
                            journal_entry=je,
                            line_number=line_no,
                            gl_account_id=coa.id,
                            transaction_id=None,
                            transaction_currency=func_cur,
                            transaction_debit_amount=abs_delta if delta > 0 else Decimal("0.0000"),
                            transaction_credit_amount=abs_delta if delta < 0 else Decimal("0.0000"),
                            functional_debit_amount=abs_delta if delta > 0 else Decimal("0.0000"),
                            functional_credit_amount=abs_delta if delta < 0 else Decimal("0.0000"),
                            fx_rate_id=chosen.id,
                            applied_rate=it["applied_rate"],
                            conversion_direction=it["conversion_direction"],
                            rate_source=chosen.rate_source,
                            rate_type="closing",
                            rate_effective_at=chosen.effective_at,
                            historical_fx_rate_id=None,
                            historical_applied_rate=None,
                            fx_snapshot_id=None,
                            oci_or_pnl=it["oci_or_pnl"],
                            is_monetary_line=True,
                            status=je_status,
                            approved_by_membership_id=None if requires_approval else membership_id,
                        )
                        line_no += 1
                        # Offsetting unrealized FX P&L or OCI line
                        j_repo.add_line(
                            journal_entry=je,
                            line_number=line_no,
                            gl_account_id=offset_gl_id,
                            transaction_id=None,
                            transaction_currency=func_cur,
                            transaction_debit_amount=abs_delta if delta < 0 else Decimal("0.0000"),
                            transaction_credit_amount=abs_delta if delta > 0 else Decimal("0.0000"),
                            functional_debit_amount=abs_delta if delta < 0 else Decimal("0.0000"),
                            functional_credit_amount=abs_delta if delta > 0 else Decimal("0.0000"),
                            fx_rate_id=chosen.id,
                            applied_rate=it["applied_rate"],
                            conversion_direction=it["conversion_direction"],
                            rate_source=chosen.rate_source,
                            rate_type="closing",
                            rate_effective_at=chosen.effective_at,
                            historical_fx_rate_id=None,
                            historical_applied_rate=None,
                            fx_snapshot_id=None,
                            oci_or_pnl=it["oci_or_pnl"],
                            is_monetary_line=False,
                            status=je_status,
                            approved_by_membership_id=None if requires_approval else membership_id,
                        )
                        line_no += 1
                    je_id = je.id
                else:
                    run_status = "posted"

                run = FxRevaluationRun(
                    firm_id=firm_id,
                    client_id=client.id,
                    period_id=period.id,
                    valuation_date=valuation_date,
                    closing_rate_as_of=closing_as_of,
                    rate_source=pref_source,
                    reversal_policy_applied=reversal_policy,
                    idempotency_key=effective_idem,
                    functional_currency=func_cur,
                    net_unrealized_fx_pnl=net_pnl,
                    net_unrealized_fx_oci=net_oci,
                    status=run_status,
                    journal_entry_id=je_id,
                    created_by_membership_id=membership_id,
                    approved_by_membership_id=None if (non_zero_items and requires_approval) else membership_id,
                    posted_at=None if (non_zero_items and requires_approval) else now,
                )
                ts.add(run)
                ts.flush()

                created_lines: list[FxRevaluationLine] = []
                for it in reval_items:
                    chosen = it["chosen"]
                    rl = FxRevaluationLine(
                        firm_id=firm_id,
                        revaluation_run_id=run.id,
                        client_id=client.id,
                        gl_account_id=it["coa"].id,
                        foreign_currency=it["foreign_currency"],
                        foreign_balance_signed=it["foreign_balance_signed"],
                        prior_carrying_functional=it["prior_carrying_functional"],
                        remeasured_functional=it["remeasured_functional"],
                        unrealized_fx_delta=it["unrealized_fx_delta"],
                        oci_or_pnl=it["oci_or_pnl"],
                        fx_rate_id=chosen.id,
                        applied_rate=it["applied_rate"],
                        conversion_direction=it["conversion_direction"],
                        rate_source=chosen.rate_source,
                        rate_effective_at=chosen.effective_at,
                    )
                    ts.add(rl)
                    created_lines.append(rl)
                ts.flush()

                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="fx.revaluation_run_created",
                    entity_type="fx_revaluation_run",
                    entity_id=run.id,
                    new_state_ref={
                        "client_id": str(client.id),
                        "period_id": str(period.id),
                        "valuation_date": valuation_date.isoformat(),
                        "status": run.status,
                        "reversal_policy_applied": run.reversal_policy_applied,
                        "net_unrealized_fx_pnl": str(run.net_unrealized_fx_pnl),
                        "net_unrealized_fx_oci": str(run.net_unrealized_fx_oci),
                        "journal_entry_id": str(je_id) if je_id else None,
                        "line_count": len(created_lines),
                    },
                )
                resp = self._to_response(run, created_lines)
                idem_repo.save_record(
                    operation="fx.run_revaluation",
                    idempotency_key=effective_idem,
                    request_hash=req_hash,
                    resource_type="fx_revaluation_run",
                    resource_id=run.id,
                    status_code=201,
                    response_payload=resp.model_dump(mode="json"),
                )
                return resp, True
        except IntegrityError as exc:
            raise ConflictError("Duplicate FX revaluation run detected") from exc

    def approve_and_post_revaluation(
        self,
        ctx: AuthContext,
        *,
        run_id: uuid.UUID,
        payload: FxRevaluationApproveRequest,
    ) -> FxRevaluationRunResponse:
        AuthorizationService.authorize(ctx, required_permission="journals:post")
        firm_id, membership_id = require_firm_context(ctx)
        with tenant_session(self._session_factory, firm_id) as ts:
            run = ts.execute(
                select(FxRevaluationRun)
                .where(FxRevaluationRun.firm_id == firm_id, FxRevaluationRun.id == run_id)
                .with_for_update()
            ).scalar_one_or_none()
            if run is None:
                raise NotFoundError("FX revaluation run was not found")
            assert_client_abac(
                ts, ctx, firm_id, run.client_id, settings=self._settings, require_write=True
            )
            if run.status not in ("draft", "pending_approval"):
                raise ConflictError(f"Revaluation run in status '{run.status}' cannot be posted")
            period = PeriodRepository(ts, firm_id).get_by_id(run.period_id)
            if period is None or period.close_status == "closed":
                raise ConflictError("Cannot post FX revaluation into a closed period")

            if run.journal_entry_id is not None:
                j_repo = JournalRepository(ts, firm_id)
                je = j_repo.get_by_id(run.journal_entry_id, for_update=True)
                if je is None:
                    raise NotFoundError("Linked revaluation journal was not found")
                if je.requires_approval and je.created_by_membership_id == membership_id:
                    raise PolicyViolationError(
                        "Segregation of duties violation: creator cannot approve their own FX revaluation run"
                    )
                now = datetime.now(timezone.utc)
                lines = j_repo.list_lines(je.id)
                je.approved_by_membership_id = membership_id
                je.approval_rationale = payload.decision_rationale.strip()
                je.posted_at = now
                je.status = "posted"
                for ln in lines:
                    ln.status = "posted"
                    ln.approved_by_membership_id = membership_id
                ts.add(
                    ApprovalDecision(
                        firm_id=firm_id,
                        client_id=run.client_id,
                        period_id=run.period_id,
                        target_type="fx_revaluation_run",
                        ledger_entry_id=lines[0].id if lines else None,
                        requested_by_membership_id=run.created_by_membership_id,
                        decided_by_membership_id=membership_id,
                        decision_status="approved",
                        decision_rationale=payload.decision_rationale.strip(),
                        decided_at=now,
                    )
                )
            else:
                now = datetime.now(timezone.utc)

            run.approved_by_membership_id = membership_id
            run.posted_at = now
            run.status = "posted"
            ts.flush()

            rev_lines = list(
                ts.execute(
                    select(FxRevaluationLine).where(
                        FxRevaluationLine.firm_id == firm_id,
                        FxRevaluationLine.revaluation_run_id == run.id,
                    )
                ).scalars().all()
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=membership_id,
                actor_role=ctx.active_role_code or "partner_approver",
                action="fx.revaluation_run_posted",
                entity_type="fx_revaluation_run",
                entity_id=run.id,
                previous_state_ref={"status": "pending_approval"},
                new_state_ref={
                    "status": "posted",
                    "approved_by_membership_id": str(membership_id),
                    "journal_entry_id": str(run.journal_entry_id) if run.journal_entry_id else None,
                },
            )
            return self._to_response(run, rev_lines)

    def reverse_revaluation_to_next_period(
        self,
        ctx: AuthContext,
        *,
        run_id: uuid.UUID,
        payload: FxRevaluationReverseRequest,
    ) -> FxRevaluationRunResponse:
        AuthorizationService.authorize(ctx, required_permission="journals:reverse")
        firm_id, membership_id = require_firm_context(ctx)
        with tenant_session(self._session_factory, firm_id) as ts:
            acquire_advisory_lock(ts, f"clientvault.fx_reval_rev.{firm_id}.{run_id}")
            run = ts.execute(
                select(FxRevaluationRun)
                .where(FxRevaluationRun.firm_id == firm_id, FxRevaluationRun.id == run_id)
                .with_for_update()
            ).scalar_one_or_none()
            if run is None:
                raise NotFoundError("FX revaluation run was not found")
            assert_client_abac(
                ts, ctx, firm_id, run.client_id, settings=self._settings, require_write=True
            )
            if run.status != "posted":
                raise ConflictError("Only posted FX revaluation runs can be reversed")
            if run.reversal_journal_entry_id is not None:
                raise ConflictError("FX revaluation run has already been reversed")
            if run.journal_entry_id is None:
                raise ConflictError("Zero-delta revaluation run has no journal entry to reverse")

            next_period = PeriodRepository(ts, firm_id).get_by_id(payload.next_period_id)
            if next_period is None or next_period.client_id != run.client_id:
                raise ValidationError("next_period_id must belong to the client")
            if next_period.close_status == "closed":
                raise ConflictError("Cannot post revaluation reversal into a closed period")
            rev_date = payload.reversal_date or next_period.start_date
            if rev_date < next_period.start_date or rev_date > next_period.end_date:
                raise ValidationError("reversal_date must fall within next_period_id")

            j_repo = JournalRepository(ts, firm_id)
            orig_je = j_repo.get_by_id(run.journal_entry_id, for_update=True)
            if orig_je is None:
                raise NotFoundError("Original revaluation journal was not found")
            orig_lines = j_repo.list_lines(orig_je.id)
            now = datetime.now(timezone.utc)
            rev_je = j_repo.create_journal(
                client_id=orig_je.client_id,
                period_id=next_period.id,
                journal_ref=f"REV-{orig_je.journal_ref[:110]}",
                idempotency_key=validate_idempotency_key(payload.idempotency_key),
                entry_kind="revaluation_reversal",
                entry_date=rev_date,
                description=f"Period-start reversal of {orig_je.journal_ref}: {payload.reason.strip()}",
                functional_currency=orig_je.functional_currency,
                total_functional_debit=orig_je.total_functional_credit,
                total_functional_credit=orig_je.total_functional_debit,
                requires_approval=False,
                is_legacy_single_sided=False,
                reverses_journal_entry_id=orig_je.id,
                created_by_membership_id=membership_id,
                approved_by_membership_id=membership_id,
                approval_rationale=payload.reason.strip(),
                posted_at=now,
                status="posted",
            )
            for idx, ol in enumerate(orig_lines, start=1):
                rl = j_repo.add_line(
                    journal_entry=rev_je,
                    line_number=idx,
                    gl_account_id=ol.gl_account_id,
                    transaction_id=None,
                    transaction_currency=ol.transaction_currency or ol.currency,
                    transaction_debit_amount=ol.transaction_credit_amount or ol.credit_amount,
                    transaction_credit_amount=ol.transaction_debit_amount or ol.debit_amount,
                    functional_debit_amount=ol.functional_credit_amount or Decimal("0.0000"),
                    functional_credit_amount=ol.functional_debit_amount or Decimal("0.0000"),
                    fx_rate_id=ol.fx_rate_id,
                    applied_rate=ol.applied_rate or _IDENTITY_RATE,
                    conversion_direction=ol.conversion_direction or "identity",
                    rate_source=ol.rate_source,
                    rate_type=ol.rate_type,
                    rate_effective_at=ol.rate_effective_at,
                    historical_fx_rate_id=None,
                    historical_applied_rate=None,
                    fx_snapshot_id=None,
                    oci_or_pnl=ol.oci_or_pnl,
                    is_monetary_line=ol.is_monetary_line,
                    status="posted",
                    approved_by_membership_id=membership_id,
                )
                rl.reverses_entry_id = ol.id

            orig_je.status = "reversed"
            run.reversal_journal_entry_id = rev_je.id
            run.status = "reversed"
            ts.flush()

            rev_lines = list(
                ts.execute(
                    select(FxRevaluationLine).where(
                        FxRevaluationLine.firm_id == firm_id,
                        FxRevaluationLine.revaluation_run_id == run.id,
                    )
                ).scalars().all()
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=membership_id,
                actor_role=ctx.active_role_code or "partner_approver",
                action="fx.revaluation_reversed",
                entity_type="fx_revaluation_run",
                entity_id=run.id,
                previous_state_ref={"status": "posted"},
                new_state_ref={
                    "status": "reversed",
                    "reversal_journal_entry_id": str(rev_je.id),
                    "next_period_id": str(next_period.id),
                },
            )
            return self._to_response(run, rev_lines)

    def get_revaluation_run(
        self, ctx: AuthContext, *, run_id: uuid.UUID
    ) -> FxRevaluationRunResponse:
        AuthorizationService.authorize(ctx, required_permission="journals:read")
        firm_id, _ = require_firm_context(ctx)
        with tenant_session(self._session_factory, firm_id) as ts:
            run = ts.execute(
                select(FxRevaluationRun).where(
                    FxRevaluationRun.firm_id == firm_id, FxRevaluationRun.id == run_id
                )
            ).scalar_one_or_none()
            if run is None:
                raise NotFoundError("FX revaluation run was not found")
            assert_client_abac(
                ts, ctx, firm_id, run.client_id, settings=self._settings, require_write=False
            )
            lines = list(
                ts.execute(
                    select(FxRevaluationLine).where(
                        FxRevaluationLine.firm_id == firm_id,
                        FxRevaluationLine.revaluation_run_id == run.id,
                    )
                ).scalars().all()
            )
            return self._to_response(run, lines)
