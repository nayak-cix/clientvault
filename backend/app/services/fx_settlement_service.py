"""MC-02B Phase 5: Realized FX settlement allocation engine (full, partial, multiple settlements)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import AppSettings
from app.core.currencies import quantize_for_currency, validate_monetary_precision
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PolicyViolationError,
    ValidationError,
)
from app.db.models.accounting import ChartOfAccount, JournalEntry, LedgerEntry
from app.db.models.fx_accounting import (
    FxRevaluationLine,
    FxRevaluationRun,
    SettlementAllocation,
)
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
from app.repositories.transactions import AccountingAccountRepository
from app.schemas.fx_accounting import (
    SettlementAllocationRequest,
    SettlementAllocationResponse,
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


class FxSettlementService:
    """Allocates full, partial, or multiple settlements against foreign monetary open items and posts realized FX."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        settings: AppSettings | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings

    def record_settlement(
        self,
        ctx: AuthContext,
        payload: SettlementAllocationRequest,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[SettlementAllocationResponse, bool]:
        AuthorizationService.authorize(ctx, required_permission="journals:create")
        firm_id, membership_id = require_firm_context(ctx)
        effective_idem = validate_idempotency_key(idempotency_key or payload.idempotency_key)
        req_hash = canonical_request_hash(payload.model_dump(mode="json"))

        try:
            with tenant_session(self._session_factory, firm_id) as ts:
                # Serialize concurrent partial/full settlements against the same originating ledger line
                acquire_advisory_lock(
                    ts, f"clientvault.settlement.{firm_id}.{payload.origin_ledger_entry_id}"
                )
                idem_repo = IdempotencyRepository(ts, firm_id)
                replay = idem_repo.check_or_raise_conflict(
                    operation="fx.record_settlement",
                    idempotency_key=effective_idem,
                    request_hash=req_hash,
                )
                if replay is not None:
                    return SettlementAllocationResponse.model_validate(replay.response_payload), False

                client = ClientRepository(ts, firm_id).get_by_id(payload.client_id)
                if client is None or client.status in ("archived", "inactive"):
                    raise NotFoundError("Active client was not found")
                assert_client_abac(
                    ts, ctx, firm_id, client.id, settings=self._settings, require_write=True
                )

                period = PeriodRepository(ts, firm_id).get_by_id(payload.period_id)
                if period is None or period.client_id != client.id:
                    raise ValidationError("period_id must belong to the specified client")
                if period.close_status == "closed":
                    raise ConflictError("Cannot record settlement into a closed accounting period")
                if payload.settlement_date < period.start_date or payload.settlement_date > period.end_date:
                    raise ValidationError("settlement_date must fall within the accounting period")

                origin = ts.execute(
                    select(LedgerEntry)
                    .where(
                        LedgerEntry.firm_id == firm_id,
                        LedgerEntry.id == payload.origin_ledger_entry_id,
                    )
                    .with_for_update()
                ).scalar_one_or_none()
                if origin is None or origin.client_id != client.id:
                    raise NotFoundError("Originating ledger entry was not found for this client")
                if origin.status != "posted":
                    raise ConflictError("Only posted originating monetary ledger lines can be settled")

                orig_ccy = origin.transaction_currency or origin.currency
                func_cur = client.functional_currency
                orig_dr = Decimal(origin.transaction_debit_amount or origin.debit_amount)
                orig_cr = Decimal(origin.transaction_credit_amount or origin.credit_amount)
                origin_is_debit = orig_dr > Decimal("0")
                orig_total_amt = orig_dr if origin_is_debit else orig_cr

                if origin.functional_debit_amount is None or origin.functional_credit_amount is None:
                    raise PolicyViolationError(
                        "Originating ledger entry lacks functional-currency recognition amounts"
                    )
                origin_fn_amt = Decimal(
                    origin.functional_debit_amount if origin_is_debit else origin.functional_credit_amount
                )

                try:
                    alloc_orig = validate_monetary_precision(
                        payload.allocated_original_amount, orig_ccy, field_name="allocated_original_amount"
                    )
                except ValueError as exc:
                    raise ValidationError(str(exc)) from exc

                # Check remaining unallocated open amount (excluding reversed settlement journals)
                prior_alloc_sum = Decimal(
                    ts.execute(
                        select(func.coalesce(func.sum(SettlementAllocation.allocated_original_amount), 0))
                        .join(
                            JournalEntry,
                            (JournalEntry.firm_id == SettlementAllocation.firm_id)
                            & (JournalEntry.id == SettlementAllocation.settlement_journal_entry_id),
                        )
                        .where(
                            SettlementAllocation.firm_id == firm_id,
                            SettlementAllocation.origin_ledger_entry_id == origin.id,
                            JournalEntry.status != "reversed",
                        )
                    ).scalar_one()
                )
                remaining_orig = orig_total_amt - prior_alloc_sum
                if alloc_orig > remaining_orig:
                    raise ConflictError(
                        f"Over-allocation denied: requested {alloc_orig} {orig_ccy} exceeds remaining open balance {remaining_orig} {orig_ccy}"
                    )

                acct_repo = AccountingAccountRepository(ts, firm_id)
                settle_coa = acct_repo.get_coa_by_id(payload.settlement_gl_account_id)
                if settle_coa is None or settle_coa.client_id != client.id:
                    raise ValidationError("settlement_gl_account_id must belong to the client")
                origin_coa = acct_repo.get_coa_by_id(origin.gl_account_id)
                if origin_coa is None:
                    raise NotFoundError("Origin GL account was not found")
                # IAS21-AUD-003: Non-monetary items cannot be settled as foreign-currency monetary open items
                if origin_coa.monetary_classification not in ("monetary", "unclassified"):
                    raise PolicyViolationError(
                        f"Cannot perform FX monetary settlement on non-monetary account '{origin_coa.account_code}' "
                        f"(classification='{origin_coa.monetary_classification}')"
                    )

                policy = FxPolicyRepository(ts, firm_id).get_effective_policy(client.id)
                basis_policy = (
                    policy.revaluation_reversal_policy if policy is not None else "no_reversal_cumulative"
                )
                rounding_mode = rounding_mode_from_policy(
                    policy.rounding_policy if policy is not None else "ROUND_HALF_UP"
                )
                realized_gl_id = (
                    policy.default_realized_fx_gl_account_id if policy is not None else None
                )
                requires_approval = policy.auto_post_requires_approval if policy is not None else True
                spot_max_age = (
                    payload.max_age_hours
                    if payload.max_age_hours is not None
                    else (policy.spot_rate_max_age_hours if policy is not None else 72)
                )
                pref_source = (
                    payload.rate_source
                    if payload.rate_source is not None
                    else (policy.preferred_rate_source if policy is not None else None)
                )
                allow_inv = policy.allow_inverse_rates if policy is not None else True

                # D4 settlement carrying basis:
                # - no_reversal_cumulative: pro-rata carrying = original + cumulative posted revaluations on account/currency
                # - auto_reverse_next_period: pro-rata carrying = original recognition functional amount
                carrying_total_fn = origin_fn_amt
                # IAS21-AUD-001: Pro-rate each posted revaluation delta using open exposure as of that valuation date
                if basis_policy == "no_reversal_cumulative" and orig_ccy != func_cur:
                    reval_rows = ts.execute(
                        select(
                            FxRevaluationRun.valuation_date,
                            func.coalesce(func.sum(FxRevaluationLine.unrealized_fx_delta), 0),
                        )
                        .join(
                            FxRevaluationRun,
                            (FxRevaluationRun.firm_id == FxRevaluationLine.firm_id)
                            & (FxRevaluationRun.id == FxRevaluationLine.revaluation_run_id),
                        )
                        .where(
                            FxRevaluationLine.firm_id == firm_id,
                            FxRevaluationLine.client_id == client.id,
                            FxRevaluationLine.gl_account_id == origin.gl_account_id,
                            FxRevaluationLine.foreign_currency == orig_ccy,
                            FxRevaluationRun.status == "posted",
                            FxRevaluationRun.valuation_date <= payload.settlement_date,
                        )
                        .group_by(FxRevaluationRun.valuation_date)
                        .order_by(FxRevaluationRun.valuation_date.asc())
                    ).all()
                    origin_sign = Decimal("1") if origin_is_debit else Decimal("-1")
                    allocated_reval_delta = Decimal("0.0000")
                    for val_date, val_delta in reval_rows:
                        val_delta_dec = Decimal(val_delta)
                        if val_delta_dec == Decimal("0") or origin.entry_date > val_date:
                            continue
                        settled_by_val = Decimal(
                            ts.execute(
                                select(func.coalesce(func.sum(SettlementAllocation.allocated_original_amount), 0))
                                .join(
                                    JournalEntry,
                                    (JournalEntry.firm_id == SettlementAllocation.firm_id)
                                    & (JournalEntry.id == SettlementAllocation.settlement_journal_entry_id),
                                )
                                .where(
                                    SettlementAllocation.firm_id == firm_id,
                                    SettlementAllocation.origin_ledger_entry_id == origin.id,
                                    JournalEntry.status == "posted",
                                    JournalEntry.entry_date <= val_date,
                                )
                            ).scalar_one()
                        )
                        origin_open_at_val = max(Decimal("0.0000"), orig_total_amt - settled_by_val)
                        if origin_open_at_val <= Decimal("0.0000"):
                            continue
                        acct_tx_at_val = Decimal(
                            ts.execute(
                                select(
                                    func.coalesce(
                                        func.sum(
                                            LedgerEntry.transaction_debit_amount
                                            - LedgerEntry.transaction_credit_amount
                                        ),
                                        0,
                                    )
                                ).where(
                                    LedgerEntry.firm_id == firm_id,
                                    LedgerEntry.client_id == client.id,
                                    LedgerEntry.gl_account_id == origin.gl_account_id,
                                    LedgerEntry.transaction_currency == orig_ccy,
                                    LedgerEntry.status == "posted",
                                    LedgerEntry.entry_date <= val_date,
                                )
                            ).scalar_one()
                        )
                        denom = max(abs(acct_tx_at_val), origin_open_at_val)
                        item_share = origin_open_at_val / denom if denom > Decimal("0") else Decimal("0")
                        allocated_reval_delta += origin_sign * val_delta_dec * item_share
                    carrying_total_fn = max(
                        Decimal("0.0000"),
                        origin_fn_amt + allocated_reval_delta,
                    )

                # If final settlement closes remaining open balance, derecognize exact remaining carrying functional
                prior_derec_sum = Decimal(
                    ts.execute(
                        select(func.coalesce(func.sum(SettlementAllocation.derecognized_carrying_functional), 0))
                        .join(
                            JournalEntry,
                            (JournalEntry.firm_id == SettlementAllocation.firm_id)
                            & (JournalEntry.id == SettlementAllocation.settlement_journal_entry_id),
                        )
                        .where(
                            SettlementAllocation.firm_id == firm_id,
                            SettlementAllocation.origin_ledger_entry_id == origin.id,
                            JournalEntry.status != "reversed",
                        )
                    ).scalar_one()
                )
                if alloc_orig == remaining_orig:
                    derec_carrying = quantize_for_currency(
                        max(Decimal("0.0000"), carrying_total_fn - prior_derec_sum),
                        func_cur,
                        rounding=rounding_mode,
                    )
                else:
                    ratio = alloc_orig / orig_total_amt
                    derec_carrying = quantize_for_currency(
                        carrying_total_fn * ratio,
                        func_cur,
                        rounding=rounding_mode,
                    )

                # Convert settlement amount using settlement-date spot rate
                if orig_ccy == func_cur:
                    settle_fn_amt = quantize_for_currency(alloc_orig, func_cur, rounding=rounding_mode)
                    fx_rate_id = None
                    applied_rate = _IDENTITY_RATE
                    conv_dir = "identity"
                    rate_source = None
                    rate_eff = None
                else:
                    as_of = payload.as_of or datetime(
                        payload.settlement_date.year,
                        payload.settlement_date.month,
                        payload.settlement_date.day,
                        23,
                        59,
                        59,
                        tzinfo=timezone.utc,
                    )
                    chosen, conv_dir, applied_rate = FxConversionService._select_rate_and_direction(
                        FxRepository(ts, firm_id),
                        from_currency=orig_ccy,
                        to_currency=func_cur,
                        as_of=as_of,
                        rate_source=pref_source,
                        rate_type=payload.rate_type,
                        allow_inverse=allow_inv,
                        max_age_hours=spot_max_age,
                    )
                    rate_dec = Decimal(chosen.exchange_rate)
                    raw_settle = (alloc_orig * rate_dec) if conv_dir == "direct" else (alloc_orig / rate_dec)
                    settle_fn_amt = quantize_for_currency(raw_settle, func_cur, rounding=rounding_mode)
                    fx_rate_id = chosen.id
                    rate_source = chosen.rate_source
                    rate_eff = chosen.effective_at

                # Positive realized_fx_diff_functional = FX GAIN in P&L
                # For debit origin (AR receipt): received > carrying => gain
                # For credit origin (AP payment): paid < carrying => gain
                if origin_is_debit:
                    realized_fx_gain = quantize_for_currency(
                        settle_fn_amt - derec_carrying, func_cur, rounding=rounding_mode
                    )
                else:
                    realized_fx_gain = quantize_for_currency(
                        derec_carrying - settle_fn_amt, func_cur, rounding=rounding_mode
                    )

                if realized_fx_gain != Decimal("0.0000") and realized_gl_id is None:
                    raise PolicyViolationError(
                        "default_realized_fx_gl_account_id must be configured on entity_fx_policies to recognize realized FX gain/loss"
                    )

                now = datetime.now(timezone.utc)
                je_status = "draft" if requires_approval else "posted"
                total_dr = max(settle_fn_amt, derec_carrying)

                j_repo = JournalRepository(ts, firm_id)
                je = j_repo.create_journal(
                    client_id=client.id,
                    period_id=period.id,
                    journal_ref=payload.journal_ref,
                    idempotency_key=f"settle-je-{effective_idem}",
                    entry_kind="settlement",
                    entry_date=payload.settlement_date,
                    description=payload.description or f"Settlement of {origin.journal_batch_ref} ({alloc_orig} {orig_ccy})",
                    functional_currency=func_cur,
                    total_functional_debit=total_dr,
                    total_functional_credit=total_dr,
                    requires_approval=requires_approval,
                    is_legacy_single_sided=False,
                    source_object_type="ledger_entry",
                    source_object_id=origin.id,
                    created_by_membership_id=membership_id,
                    approved_by_membership_id=None if requires_approval else membership_id,
                    approval_rationale=None if requires_approval else "Auto-posted settlement per entity FX policy",
                    posted_at=None if requires_approval else now,
                    status=je_status,
                )

                # Build balanced settlement journal lines
                if origin_is_debit:
                    # Settling AR: Dr Cash (settle_fn_amt), Cr AR (derec_carrying), Cr Gain / Dr Loss
                    j_repo.add_line(
                        journal_entry=je,
                        line_number=1,
                        gl_account_id=settle_coa.id,
                        transaction_id=payload.settlement_transaction_id,
                        transaction_currency=orig_ccy,
                        transaction_debit_amount=alloc_orig,
                        transaction_credit_amount=Decimal("0.0000"),
                        functional_debit_amount=settle_fn_amt,
                        functional_credit_amount=Decimal("0.0000"),
                        fx_rate_id=fx_rate_id,
                        applied_rate=applied_rate,
                        conversion_direction=conv_dir,
                        rate_source=rate_source,
                        rate_type=payload.rate_type if fx_rate_id else None,
                        rate_effective_at=rate_eff,
                        historical_fx_rate_id=None,
                        historical_applied_rate=None,
                        fx_snapshot_id=None,
                        oci_or_pnl=None,
                        is_monetary_line=True,
                        status=je_status,
                        approved_by_membership_id=None if requires_approval else membership_id,
                    )
                    j_repo.add_line(
                        journal_entry=je,
                        line_number=2,
                        gl_account_id=origin_coa.id,
                        transaction_id=origin.transaction_id,
                        transaction_currency=orig_ccy,
                        transaction_debit_amount=Decimal("0.0000"),
                        transaction_credit_amount=alloc_orig,
                        functional_debit_amount=Decimal("0.0000"),
                        functional_credit_amount=derec_carrying,
                        fx_rate_id=fx_rate_id,
                        applied_rate=applied_rate,
                        conversion_direction=conv_dir,
                        rate_source=rate_source,
                        rate_type=payload.rate_type if fx_rate_id else None,
                        rate_effective_at=rate_eff,
                        historical_fx_rate_id=origin.fx_rate_id,
                        historical_applied_rate=origin.applied_rate,
                        fx_snapshot_id=None,
                        oci_or_pnl=None,
                        is_monetary_line=True,
                        status=je_status,
                        approved_by_membership_id=None if requires_approval else membership_id,
                    )
                else:
                    # Settling AP: Dr AP (derec_carrying), Cr Cash (settle_fn_amt), Cr Gain / Dr Loss
                    j_repo.add_line(
                        journal_entry=je,
                        line_number=1,
                        gl_account_id=origin_coa.id,
                        transaction_id=origin.transaction_id,
                        transaction_currency=orig_ccy,
                        transaction_debit_amount=alloc_orig,
                        transaction_credit_amount=Decimal("0.0000"),
                        functional_debit_amount=derec_carrying,
                        functional_credit_amount=Decimal("0.0000"),
                        fx_rate_id=fx_rate_id,
                        applied_rate=applied_rate,
                        conversion_direction=conv_dir,
                        rate_source=rate_source,
                        rate_type=payload.rate_type if fx_rate_id else None,
                        rate_effective_at=rate_eff,
                        historical_fx_rate_id=origin.fx_rate_id,
                        historical_applied_rate=origin.applied_rate,
                        fx_snapshot_id=None,
                        oci_or_pnl=None,
                        is_monetary_line=True,
                        status=je_status,
                        approved_by_membership_id=None if requires_approval else membership_id,
                    )
                    j_repo.add_line(
                        journal_entry=je,
                        line_number=2,
                        gl_account_id=settle_coa.id,
                        transaction_id=payload.settlement_transaction_id,
                        transaction_currency=orig_ccy,
                        transaction_debit_amount=Decimal("0.0000"),
                        transaction_credit_amount=alloc_orig,
                        functional_debit_amount=Decimal("0.0000"),
                        functional_credit_amount=settle_fn_amt,
                        fx_rate_id=fx_rate_id,
                        applied_rate=applied_rate,
                        conversion_direction=conv_dir,
                        rate_source=rate_source,
                        rate_type=payload.rate_type if fx_rate_id else None,
                        rate_effective_at=rate_eff,
                        historical_fx_rate_id=None,
                        historical_applied_rate=None,
                        fx_snapshot_id=None,
                        oci_or_pnl=None,
                        is_monetary_line=True,
                        status=je_status,
                        approved_by_membership_id=None if requires_approval else membership_id,
                    )

                if realized_fx_gain != Decimal("0.0000"):
                    assert realized_gl_id is not None
                    abs_fx = abs(realized_fx_gain)
                    j_repo.add_line(
                        journal_entry=je,
                        line_number=3,
                        gl_account_id=realized_gl_id,
                        transaction_id=payload.settlement_transaction_id,
                        transaction_currency=func_cur,
                        transaction_debit_amount=abs_fx if realized_fx_gain < 0 else Decimal("0.0000"),
                        transaction_credit_amount=abs_fx if realized_fx_gain > 0 else Decimal("0.0000"),
                        functional_debit_amount=abs_fx if realized_fx_gain < 0 else Decimal("0.0000"),
                        functional_credit_amount=abs_fx if realized_fx_gain > 0 else Decimal("0.0000"),
                        fx_rate_id=fx_rate_id,
                        applied_rate=applied_rate,
                        conversion_direction=conv_dir,
                        rate_source=rate_source,
                        rate_type=payload.rate_type if fx_rate_id else None,
                        rate_effective_at=rate_eff,
                        historical_fx_rate_id=None,
                        historical_applied_rate=None,
                        fx_snapshot_id=None,
                        oci_or_pnl="pnl",
                        is_monetary_line=False,
                        status=je_status,
                        approved_by_membership_id=None if requires_approval else membership_id,
                    )

                alloc = SettlementAllocation(
                    firm_id=firm_id,
                    client_id=client.id,
                    period_id=period.id,
                    idempotency_key=effective_idem,
                    origin_ledger_entry_id=origin.id,
                    origin_transaction_id=origin.transaction_id,
                    settlement_transaction_id=payload.settlement_transaction_id,
                    settlement_journal_entry_id=je.id,
                    settlement_date=payload.settlement_date,
                    original_currency=orig_ccy,
                    functional_currency=func_cur,
                    allocated_original_amount=alloc_orig,
                    carrying_basis_policy=basis_policy,
                    derecognized_carrying_functional=derec_carrying,
                    settlement_functional_amount=settle_fn_amt,
                    realized_fx_diff_functional=realized_fx_gain,
                    fx_rate_id=fx_rate_id,
                    settlement_applied_rate=applied_rate,
                    conversion_direction=conv_dir,
                    rate_source=rate_source,
                    rate_effective_at=rate_eff,
                    created_by_membership_id=membership_id,
                )
                ts.add(alloc)
                ts.flush()

                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="fx.settlement_allocated",
                    entity_type="settlement_allocation",
                    entity_id=alloc.id,
                    new_state_ref={
                        "origin_ledger_entry_id": str(origin.id),
                        "settlement_journal_entry_id": str(je.id),
                        "allocated_original_amount": str(alloc_orig),
                        "original_currency": orig_ccy,
                        "derecognized_carrying_functional": str(derec_carrying),
                        "settlement_functional_amount": str(settle_fn_amt),
                        "realized_fx_diff_functional": str(realized_fx_gain),
                        "carrying_basis_policy": basis_policy,
                    },
                )
                resp = SettlementAllocationResponse.model_validate(alloc)
                idem_repo.save_record(
                    operation="fx.record_settlement",
                    idempotency_key=effective_idem,
                    request_hash=req_hash,
                    resource_type="settlement_allocation",
                    resource_id=alloc.id,
                    status_code=201,
                    response_payload=resp.model_dump(mode="json"),
                )
                return resp, True
        except IntegrityError as exc:
            raise ConflictError("Duplicate settlement allocation detected") from exc

    def list_allocations_for_origin(
        self, ctx: AuthContext, *, origin_ledger_entry_id: uuid.UUID
    ) -> list[SettlementAllocationResponse]:
        AuthorizationService.authorize(ctx, required_permission="journals:read")
        firm_id, _ = require_firm_context(ctx)
        with tenant_session(self._session_factory, firm_id) as ts:
            origin = ts.execute(
                select(LedgerEntry).where(
                    LedgerEntry.firm_id == firm_id,
                    LedgerEntry.id == origin_ledger_entry_id,
                )
            ).scalar_one_or_none()
            if origin is None:
                raise NotFoundError("Originating ledger entry was not found")
            assert_client_abac(
                ts, ctx, firm_id, origin.client_id, settings=self._settings, require_write=False
            )
            rows = list(
                ts.execute(
                    select(SettlementAllocation)
                    .where(
                        SettlementAllocation.firm_id == firm_id,
                        SettlementAllocation.origin_ledger_entry_id == origin_ledger_entry_id,
                    )
                    .order_by(SettlementAllocation.settlement_date.asc(), SettlementAllocation.created_at.asc())
                ).scalars().all()
            )
            return [SettlementAllocationResponse.model_validate(r) for r in rows]
