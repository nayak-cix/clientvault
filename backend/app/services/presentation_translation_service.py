"""MC-02B Phase 7: Non-mutating functional-to-presentation currency translation & explicit consolidation."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import AppSettings
from app.core.currencies import quantize_for_currency, validate_currency_code
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PolicyViolationError,
    ValidationError,
)
from app.db.models.accounting import ChartOfAccount, LedgerEntry
from app.db.models.fx_accounting import (
    PresentationTranslationLine,
    PresentationTranslationRun,
)
from app.db.models.tenant import Firm
from app.db.session import tenant_session
from app.repositories.clients import ClientRepository
from app.repositories.fx import FxRepository
from app.repositories.fx_policy import FxPolicyRepository
from app.repositories.idempotency import (
    IdempotencyRepository,
    canonical_request_hash,
    validate_idempotency_key,
)
from app.repositories.periods import PeriodRepository
from app.schemas.fx_accounting import (
    ConsolidationTranslationRequest,
    ConsolidationTranslationResponse,
    PresentationTranslationLineResponse,
    PresentationTranslationRequest,
    PresentationTranslationRunResponse,
)
from app.security.audit import AuditService
from app.services._fx_governance import (
    assert_client_abac,
    require_firm_context,
    rounding_mode_from_policy,
)
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService
from app.services.fx_service import FxConversionService

_IDENTITY_RATE = Decimal("1.000000000000")
_APPLIED_RATE_SCALE = Decimal("0.000000000001")


class PresentationTranslationService:
    """Translates functional-currency trial balances to presentation currency without mutating GL tables."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        settings: AppSettings | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings

    @staticmethod
    def _to_response(
        run: PresentationTranslationRun, lines: list[PresentationTranslationLine]
    ) -> PresentationTranslationRunResponse:
        resp = PresentationTranslationRunResponse.model_validate(run)
        resp.lines = [PresentationTranslationLineResponse.model_validate(ln) for ln in lines]
        return resp

    def _translate_entity_in_session(
        self,
        ts: Session,
        *,
        ctx: AuthContext,
        firm_id: uuid.UUID,
        membership_id: uuid.UUID,
        client_id: uuid.UUID,
        period_id: uuid.UUID,
        presentation_currency_override: str | None,
        as_of_date_override,
        rate_source_override: str | None,
        ie_method_override: str | None,
        max_age_override: int | None,
        effective_idem: str,
        consolidation_batch_id: uuid.UUID | None = None,
    ) -> PresentationTranslationRunResponse:
        client = ClientRepository(ts, firm_id).get_by_id(client_id)
        if client is None:
            raise NotFoundError(f"Client {client_id} was not found")
        assert_client_abac(
            ts, ctx, firm_id, client.id, settings=self._settings, require_write=False
        )

        period = PeriodRepository(ts, firm_id).get_by_id(period_id)
        if period is None or period.client_id != client.id:
            raise ValidationError("period_id must exist and belong to the specified client")

        firm = ts.execute(select(Firm).where(Firm.id == firm_id)).scalar_one_or_none()
        if firm is None:
            raise NotFoundError("Active firm record was not found")

        policy = FxPolicyRepository(ts, firm_id).get_effective_policy(client.id)
        # IAS 21.42-43 / IAS 29 hyperinflation safety guard
        if policy is not None and policy.hyperinflation_flag:
            raise PolicyViolationError(
                f"Client {client.client_code} is flagged as hyperinflationary (hyperinflation_flag=true). "
                "Automated IAS 21 translation requires prior IAS 29 restatement and specialist review."
            )

        pres_cur = (
            validate_currency_code(presentation_currency_override).code
            if presentation_currency_override
            else firm.base_currency
        )
        func_cur = client.functional_currency
        as_of_date = as_of_date_override or period.end_date
        as_of_dt = datetime(as_of_date.year, as_of_date.month, as_of_date.day, 23, 59, 59, tzinfo=timezone.utc)
        ie_method = ie_method_override or (
            policy.income_expense_translation_method if policy is not None else "transaction_date"
        )
        pref_source = rate_source_override or (
            policy.preferred_rate_source if policy is not None else None
        )
        allow_inv = policy.allow_inverse_rates if policy is not None else True
        closing_max_age = (
            max_age_override
            if max_age_override is not None
            else (policy.closing_rate_max_age_hours if policy is not None else 24)
        )
        rounding_mode = rounding_mode_from_policy(
            policy.rounding_policy if policy is not None else "ROUND_HALF_UP"
        )

        fx_repo = FxRepository(ts, firm_id)
        if func_cur == pres_cur:
            close_rate_id = None
            close_applied = _IDENTITY_RATE
            close_dir = "identity"
            close_rate_dec = Decimal("1")
            avg_rate_id = None
            avg_applied = _IDENTITY_RATE
            avg_dir = "identity"
            avg_rate_dec = Decimal("1")
        else:
            close_row, close_dir, close_applied = FxConversionService._select_rate_and_direction(
                fx_repo,
                from_currency=func_cur,
                to_currency=pres_cur,
                as_of=as_of_dt,
                rate_source=pref_source,
                rate_type="closing",
                allow_inverse=allow_inv,
                max_age_hours=closing_max_age,
            )
            close_rate_id = close_row.id
            close_rate_dec = Decimal(close_row.exchange_rate)
            if ie_method == "period_average":
                avg_row, avg_dir, avg_applied = FxConversionService._select_rate_and_direction(
                    fx_repo,
                    from_currency=func_cur,
                    to_currency=pres_cur,
                    as_of=as_of_dt,
                    rate_source=pref_source,
                    rate_type="average",
                    allow_inverse=allow_inv,
                    max_age_hours=max_age_override,
                )
                avg_rate_id = avg_row.id
                avg_rate_dec = Decimal(avg_row.exchange_rate)
            else:
                avg_rate_id = None
                avg_applied = None
                avg_dir = "direct"
                avg_rate_dec = Decimal("1")

        # Load posted functional-currency ledger lines up to as_of_date
        entries = list(
            ts.execute(
                select(LedgerEntry).where(
                    LedgerEntry.firm_id == firm_id,
                    LedgerEntry.client_id == client.id,
                    LedgerEntry.status == "posted",
                    LedgerEntry.entry_date <= as_of_date,
                    LedgerEntry.functional_debit_amount.is_not(None),
                    LedgerEntry.functional_credit_amount.is_not(None),
                )
            ).scalars().all()
        )
        coas = {
            c.id: c
            for c in ts.execute(
                select(ChartOfAccount).where(
                    ChartOfAccount.firm_id == firm_id,
                    ChartOfAccount.client_id == client.id,
                )
            ).scalars().all()
        }

        by_account: dict[uuid.UUID, list[LedgerEntry]] = {}
        for e in entries:
            by_account.setdefault(e.gl_account_id, []).append(e)

        total_assets = Decimal("0.0000")
        total_liabilities = Decimal("0.0000")
        total_equity = Decimal("0.0000")
        total_revenue = Decimal("0.0000")
        total_expense = Decimal("0.0000")
        line_drafts: list[dict] = []

        for gl_id, acct_entries in sorted(by_account.items(), key=lambda x: str(x[0])):
            coa = coas.get(gl_id)
            if coa is None:
                continue
            fn_signed = sum(
                (Decimal(e.functional_debit_amount or 0) - Decimal(e.functional_credit_amount or 0) for e in acct_entries),
                Decimal("0.0000"),
            )
            if fn_signed == Decimal("0.0000"):
                continue

            if func_cur == pres_cur:
                pres_signed = quantize_for_currency(fn_signed, pres_cur, rounding=rounding_mode)
                rate_basis = "identity"
                applied = _IDENTITY_RATE
                rate_id = None
                direction = "identity"
            elif coa.account_type in ("asset", "liability"):
                raw = (fn_signed * close_rate_dec) if close_dir == "direct" else (fn_signed / close_rate_dec)
                pres_signed = quantize_for_currency(raw, pres_cur, rounding=rounding_mode)
                rate_basis = "closing"
                applied = close_applied
                rate_id = close_rate_id
                direction = close_dir
            elif coa.account_type in ("revenue", "expense"):
                if ie_method == "period_average":
                    raw = (fn_signed * avg_rate_dec) if avg_dir == "direct" else (fn_signed / avg_rate_dec)
                    pres_signed = quantize_for_currency(raw, pres_cur, rounding=rounding_mode)
                    rate_basis = "average"
                    applied = avg_applied or _IDENTITY_RATE
                    rate_id = avg_rate_id
                    direction = avg_dir
                else:
                    # Transaction-date spot rate per posted line (IAS 21.39(b))
                    pres_accum = Decimal("0.0000")
                    last_rate_id = None
                    last_applied = _IDENTITY_RATE
                    last_dir = "direct"
                    for e in acct_entries:
                        e_fn = Decimal(e.functional_debit_amount or 0) - Decimal(e.functional_credit_amount or 0)
                        e_dt = datetime(e.entry_date.year, e.entry_date.month, e.entry_date.day, 23, 59, 59, tzinfo=timezone.utc)
                        r_row, r_dir, r_app = FxConversionService._select_rate_and_direction(
                            fx_repo,
                            from_currency=func_cur,
                            to_currency=pres_cur,
                            as_of=e_dt,
                            rate_source=pref_source,
                            rate_type="spot",
                            allow_inverse=allow_inv,
                            max_age_hours=max_age_override,
                        )
                        r_dec = Decimal(r_row.exchange_rate)
                        e_raw = (e_fn * r_dec) if r_dir == "direct" else (e_fn / r_dec)
                        pres_accum += quantize_for_currency(e_raw, pres_cur, rounding=rounding_mode)
                        last_rate_id = r_row.id
                        last_applied = r_app
                        last_dir = r_dir
                    pres_signed = quantize_for_currency(pres_accum, pres_cur, rounding=rounding_mode)
                    rate_basis = "transaction_date"
                    # IAS21-AUD-006: Preserve 12-decimal rate provenance instead of rounding effective rate to currency minor units
                    applied = (
                        abs(pres_signed / fn_signed).quantize(_APPLIED_RATE_SCALE)
                        if fn_signed != 0
                        else last_applied
                    )
                    rate_id = last_rate_id
                    direction = last_dir
            else:
                # Equity: historical rate per line (entry_date spot rate, IAS 21.39(c))
                pres_accum = Decimal("0.0000")
                last_rate_id = None
                last_applied = _IDENTITY_RATE
                last_dir = "direct"
                for e in acct_entries:
                    e_fn = Decimal(e.functional_debit_amount or 0) - Decimal(e.functional_credit_amount or 0)
                    e_dt = datetime(e.entry_date.year, e.entry_date.month, e.entry_date.day, 23, 59, 59, tzinfo=timezone.utc)
                    r_row, r_dir, r_app = FxConversionService._select_rate_and_direction(
                        fx_repo,
                        from_currency=func_cur,
                        to_currency=pres_cur,
                        as_of=e_dt,
                        rate_source=pref_source,
                        rate_type="spot",
                        allow_inverse=allow_inv,
                        max_age_hours=max_age_override,
                    )
                    r_dec = Decimal(r_row.exchange_rate)
                    e_raw = (e_fn * r_dec) if r_dir == "direct" else (e_fn / r_dec)
                    pres_accum += quantize_for_currency(e_raw, pres_cur, rounding=rounding_mode)
                    last_rate_id = r_row.id
                    last_applied = r_app
                    last_dir = r_dir
                pres_signed = quantize_for_currency(pres_accum, pres_cur, rounding=rounding_mode)
                rate_basis = "historical"
                applied = last_applied
                rate_id = last_rate_id
                direction = last_dir

            # Accumulate natural-sign statement totals
            if coa.account_type == "asset":
                total_assets += pres_signed  # debit positive
            elif coa.account_type == "liability":
                total_liabilities += -pres_signed  # credit positive
            elif coa.account_type == "equity":
                total_equity += -pres_signed  # credit positive
            elif coa.account_type == "revenue":
                total_revenue += -pres_signed  # credit positive
            elif coa.account_type == "expense":
                total_expense += pres_signed  # debit positive

            line_drafts.append(
                {
                    "gl_account_id": gl_id,
                    "account_type": coa.account_type,
                    "functional_balance_signed": fn_signed,
                    "presentation_balance_signed": pres_signed,
                    "rate_basis": rate_basis,
                    "applied_rate": applied if applied > 0 else _IDENTITY_RATE,
                    "fx_rate_id": rate_id,
                    "conversion_direction": direction,
                }
            )

        net_income = total_revenue - total_expense
        # CTA (OCI translation reserve): residual balancing Assets = Liabilities + Equity + Net Income + CTA
        cta_oci = quantize_for_currency(
            total_assets - (total_liabilities + total_equity + net_income),
            pres_cur,
            rounding=rounding_mode,
        )

        run = PresentationTranslationRun(
            firm_id=firm_id,
            client_id=client.id,
            period_id=period.id,
            consolidation_batch_id=consolidation_batch_id,
            idempotency_key=effective_idem,
            as_of_date=as_of_date,
            functional_currency=func_cur,
            presentation_currency=pres_cur,
            income_expense_method=ie_method,
            closing_fx_rate_id=close_rate_id,
            closing_applied_rate=close_applied,
            average_fx_rate_id=avg_rate_id,
            average_applied_rate=avg_applied,
            total_assets_presentation=total_assets,
            total_liabilities_presentation=total_liabilities,
            total_equity_presentation=total_equity,
            net_income_presentation=net_income,
            cta_oci_amount=cta_oci,
            rate_source=pref_source,
            created_by_membership_id=membership_id,
        )
        ts.add(run)
        ts.flush()

        created_lines: list[PresentationTranslationLine] = []
        for ld in line_drafts:
            line = PresentationTranslationLine(
                firm_id=firm_id,
                translation_run_id=run.id,
                client_id=client.id,
                **ld,
            )
            ts.add(line)
            created_lines.append(line)
        ts.flush()

        AuditService.record_firm_audit_event(
            ts,
            firm_id=firm_id,
            actor_user_id=ctx.user_id,
            actor_membership_id=membership_id,
            actor_role=ctx.active_role_code or "member",
            action="reporting.presentation_translated",
            entity_type="presentation_translation_run",
            entity_id=run.id,
            new_state_ref={
                "client_id": str(client.id),
                "period_id": str(period.id),
                "functional_currency": func_cur,
                "presentation_currency": pres_cur,
                "income_expense_method": ie_method,
                "total_assets_presentation": str(total_assets),
                "total_liabilities_presentation": str(total_liabilities),
                "total_equity_presentation": str(total_equity),
                "net_income_presentation": str(net_income),
                "cta_oci_amount": str(cta_oci),
                "consolidation_batch_id": str(consolidation_batch_id) if consolidation_batch_id else None,
            },
        )
        return self._to_response(run, created_lines)

    def translate_entity(
        self,
        ctx: AuthContext,
        payload: PresentationTranslationRequest,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[PresentationTranslationRunResponse, bool]:
        AuthorizationService.authorize(ctx, required_permission="reporting:translate")
        firm_id, membership_id = require_firm_context(ctx)
        effective_idem = validate_idempotency_key(idempotency_key or payload.idempotency_key)
        req_hash = canonical_request_hash(payload.model_dump(mode="json"))

        try:
            with tenant_session(self._session_factory, firm_id) as ts:
                idem_repo = IdempotencyRepository(ts, firm_id)
                replay = idem_repo.check_or_raise_conflict(
                    operation="reporting.translate_entity",
                    idempotency_key=effective_idem,
                    request_hash=req_hash,
                )
                if replay is not None:
                    return PresentationTranslationRunResponse.model_validate(replay.response_payload), False

                resp = self._translate_entity_in_session(
                    ts,
                    ctx=ctx,
                    firm_id=firm_id,
                    membership_id=membership_id,
                    client_id=payload.client_id,
                    period_id=payload.period_id,
                    presentation_currency_override=payload.presentation_currency,
                    as_of_date_override=payload.as_of_date,
                    rate_source_override=payload.rate_source,
                    ie_method_override=payload.income_expense_method,
                    max_age_override=payload.max_age_hours,
                    effective_idem=effective_idem,
                )
                idem_repo.save_record(
                    operation="reporting.translate_entity",
                    idempotency_key=effective_idem,
                    request_hash=req_hash,
                    resource_type="presentation_translation_run",
                    resource_id=resp.id,
                    status_code=201,
                    response_payload=resp.model_dump(mode="json"),
                )
                return resp, True
        except IntegrityError as exc:
            raise ConflictError("Duplicate presentation translation run detected") from exc

    def translate_consolidation(
        self,
        ctx: AuthContext,
        payload: ConsolidationTranslationRequest,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[ConsolidationTranslationResponse, bool]:
        """D2: Explicit caller-selected entity consolidation with fail-closed per-entity ClientAccessGrant ABAC."""
        AuthorizationService.authorize(ctx, required_permission="reporting:translate")
        firm_id, membership_id = require_firm_context(ctx)
        effective_idem = validate_idempotency_key(idempotency_key or payload.idempotency_key)
        req_hash = canonical_request_hash(payload.model_dump(mode="json"))

        try:
            with tenant_session(self._session_factory, firm_id) as ts:
                idem_repo = IdempotencyRepository(ts, firm_id)
                replay = idem_repo.check_or_raise_conflict(
                    operation="reporting.translate_consolidation",
                    idempotency_key=effective_idem,
                    request_hash=req_hash,
                )
                if replay is not None:
                    return ConsolidationTranslationResponse.model_validate(replay.response_payload), False

                batch_id = uuid.uuid4()
                entity_runs: list[PresentationTranslationRunResponse] = []
                participating_ids: list[uuid.UUID] = []
                tot_a = Decimal("0.0000")
                tot_l = Decimal("0.0000")
                tot_e = Decimal("0.0000")
                tot_ni = Decimal("0.0000")
                tot_cta = Decimal("0.0000")
                pres_cur = None

                # Fail-closed ABAC check across ALL requested entities before translating any
                for item in payload.entity_periods:
                    cid = item.get("client_id")
                    pid = item.get("period_id")
                    if cid is None or pid is None:
                        raise ValidationError("Each entity_periods entry must contain client_id and period_id")
                    assert_client_abac(
                        ts, ctx, firm_id, cid, settings=self._settings, require_write=False
                    )

                for idx, item in enumerate(payload.entity_periods, start=1):
                    cid = item["client_id"]
                    pid = item["period_id"]
                    er = self._translate_entity_in_session(
                        ts,
                        ctx=ctx,
                        firm_id=firm_id,
                        membership_id=membership_id,
                        client_id=cid,
                        period_id=pid,
                        presentation_currency_override=payload.presentation_currency,
                        as_of_date_override=payload.as_of_date,
                        rate_source_override=payload.rate_source,
                        ie_method_override=payload.income_expense_method,
                        max_age_override=payload.max_age_hours,
                        effective_idem=f"{effective_idem}-{idx}",
                        consolidation_batch_id=batch_id,
                    )
                    entity_runs.append(er)
                    participating_ids.append(cid)
                    pres_cur = er.presentation_currency
                    tot_a += er.total_assets_presentation
                    tot_l += er.total_liabilities_presentation
                    tot_e += er.total_equity_presentation
                    tot_ni += er.net_income_presentation
                    tot_cta += er.cta_oci_amount

                resp = ConsolidationTranslationResponse(
                    consolidation_batch_id=batch_id,
                    presentation_currency=pres_cur or "",
                    participating_client_ids=participating_ids,
                    total_assets_presentation=tot_a,
                    total_liabilities_presentation=tot_l,
                    total_equity_presentation=tot_e,
                    net_income_presentation=tot_ni,
                    total_cta_oci_amount=tot_cta,
                    entity_runs=entity_runs,
                )
                idem_repo.save_record(
                    operation="reporting.translate_consolidation",
                    idempotency_key=effective_idem,
                    request_hash=req_hash,
                    resource_type="presentation_translation_run",
                    resource_id=batch_id,
                    status_code=201,
                    response_payload=resp.model_dump(mode="json"),
                )
                return resp, True
        except IntegrityError as exc:
            raise ConflictError("Duplicate consolidation translation batch detected") from exc
