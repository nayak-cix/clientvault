"""MC-02B Phase 2 service: entity FX policies, CoA monetary classification, and functional-currency journals."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import AppSettings
from app.core.currencies import (
    currency_quantum,
    quantize_for_currency,
    validate_monetary_precision,
)
from app.core.exceptions import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    PolicyViolationError,
    TenantContextError,
    ValidationError,
)
from app.db.models.accounting import ChartOfAccount, EntityFxPolicy, JournalEntry
from app.db.models.fx import FxRate
from app.db.models.fx_accounting import SettlementAllocation
from app.db.models.governance import SystemConfiguration
from app.db.models.operations import ApprovalDecision
from app.db.models.rag import ClientAccessGrant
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
from app.repositories.rag import ClientAccessGrantRepository
from app.repositories.transactions import AccountingAccountRepository
from app.schemas.fx_accounting import (
    InitialRecognitionRequest,
    JournalApproveRequest,
    JournalReverseRequest,
    JournalSubmitRequest,
    JournalSupersedeRequest,
)
from app.schemas.ledger import (
    ChartOfAccountClassificationUpdateRequest,
    EntityFxPolicyResponse,
    EntityFxPolicyUpsertRequest,
    JournalEntryCreateRequest,
    JournalEntryResponse,
    LedgerEntryResponse,
)
from app.schemas.transactions import ChartOfAccountResponse
from app.security.audit import AuditService
from app.services._fx_governance import acquire_advisory_lock, rounding_mode_from_policy
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService
from app.services.fx_service import FxConversionService

_ABAC_STRICT_KEY = "rag.abac_strict"
_CLIENT_ABAC_EXEMPT_ROLES = frozenset({"firm_admin", "partner_approver"})
_IDENTITY_RATE = Decimal("1.000000000000")


class FunctionalLedgerService:
    """Tenant-isolated, ABAC-enforced service for functional-currency GL foundations."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        settings: AppSettings | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings

    @staticmethod
    def _require_firm(ctx: AuthContext) -> tuple[uuid.UUID, uuid.UUID]:
        if ctx.active_firm_id is None or ctx.active_membership_id is None:
            raise TenantContextError("Active firm context and membership are required")
        return ctx.active_firm_id, ctx.active_membership_id

    def _should_enforce_client_abac(
        self, session: Session, ctx: AuthContext, firm_id: uuid.UUID
    ) -> bool:
        role = (ctx.active_role_code or "").strip()
        if role in _CLIENT_ABAC_EXEMPT_ROLES:
            return False
        membership_id = ctx.active_membership_id
        if membership_id is None:
            raise AuthorizationError("Membership context is required")
        if self._settings is not None and self._settings.rag_abac_strict_client_grants:
            return True
        cfg = session.execute(
            select(SystemConfiguration).where(
                SystemConfiguration.firm_id == firm_id,
                SystemConfiguration.config_key == _ABAC_STRICT_KEY,
            )
        ).scalar_one_or_none()
        if cfg is not None and isinstance(cfg.config_value, dict) and bool(
            cfg.config_value.get("strict")
        ):
            return True
        return ClientAccessGrantRepository(session, firm_id).has_grants_for_membership(
            membership_id
        )

    def _assert_client_abac(
        self,
        session: Session,
        ctx: AuthContext,
        firm_id: uuid.UUID,
        client_id: uuid.UUID,
        *,
        require_write: bool = False,
    ) -> None:
        if not self._should_enforce_client_abac(session, ctx, firm_id):
            return
        membership_id = ctx.active_membership_id
        assert membership_id is not None
        grant = session.execute(
            select(ClientAccessGrant).where(
                ClientAccessGrant.firm_id == firm_id,
                ClientAccessGrant.membership_id == membership_id,
                ClientAccessGrant.client_id == client_id,
            )
        ).scalar_one_or_none()
        if grant is None:
            raise AuthorizationError(
                "Cross-client access denied: membership lacks an active client grant"
            )
        if require_write and grant.access_level == "read":
            raise AuthorizationError(
                "Client grant allows read-only access; write operation denied"
            )

    @staticmethod
    def _policy_to_response(
        firm_id: uuid.UUID,
        client_id: uuid.UUID | None,
        policy: EntityFxPolicy | None,
    ) -> EntityFxPolicyResponse:
        if policy is None:
            return EntityFxPolicyResponse(
                firm_id=firm_id,
                client_id=client_id,
                scope="system_default",
            )
        scope = "client_override" if policy.client_id is not None else "firm_default"
        return EntityFxPolicyResponse(
            id=policy.id,
            firm_id=policy.firm_id,
            client_id=policy.client_id,
            scope=scope,  # type: ignore[arg-type]
            version=policy.version,
            is_active=policy.is_active,
            allow_legacy_single_sided_posting=policy.allow_legacy_single_sided_posting,
            revaluation_reversal_policy=policy.revaluation_reversal_policy,  # type: ignore[arg-type]
            non_monetary_fx_oci_enabled=policy.non_monetary_fx_oci_enabled,
            spot_rate_max_age_hours=policy.spot_rate_max_age_hours,
            closing_rate_max_age_hours=policy.closing_rate_max_age_hours,
            preferred_rate_source=policy.preferred_rate_source,
            allow_inverse_rates=policy.allow_inverse_rates,
            allow_cross_currency_gl_posting=policy.allow_cross_currency_gl_posting,
            rounding_policy=policy.rounding_policy,  # type: ignore[arg-type]
            max_rounding_residual_abs=policy.max_rounding_residual_abs,
            require_revaluation_before_close=policy.require_revaluation_before_close,
            auto_post_requires_approval=policy.auto_post_requires_approval,
            income_expense_translation_method=policy.income_expense_translation_method,  # type: ignore[arg-type]
            hyperinflation_flag=policy.hyperinflation_flag,
            default_unrealized_fx_gl_account_id=policy.default_unrealized_fx_gl_account_id,
            default_realized_fx_gl_account_id=policy.default_realized_fx_gl_account_id,
            default_oci_translation_gl_account_id=policy.default_oci_translation_gl_account_id,
            default_oci_non_monetary_gl_account_id=policy.default_oci_non_monetary_gl_account_id,
            default_rounding_gl_account_id=policy.default_rounding_gl_account_id,
            updated_by_membership_id=policy.updated_by_membership_id,
            updated_at=policy.updated_at,
        )

    @staticmethod
    def _journal_to_response(je: JournalEntry, lines: list) -> JournalEntryResponse:
        resp = JournalEntryResponse.model_validate(je)
        resp.lines = [LedgerEntryResponse.model_validate(ln) for ln in lines]
        return resp

    def get_effective_fx_policy(
        self, ctx: AuthContext, *, client_id: uuid.UUID | None = None
    ) -> EntityFxPolicyResponse:
        AuthorizationService.authorize(ctx, required_permission="journals:read")
        firm_id, _ = self._require_firm(ctx)
        with tenant_session(self._session_factory, firm_id) as ts:
            if client_id is not None:
                client = ClientRepository(ts, firm_id).get_by_id(client_id)
                if client is None:
                    raise NotFoundError("Client was not found")
                self._assert_client_abac(ts, ctx, firm_id, client_id, require_write=False)
            policy = FxPolicyRepository(ts, firm_id).get_effective_policy(client_id)
            return self._policy_to_response(firm_id, client_id, policy)

    def upsert_entity_fx_policy(
        self,
        ctx: AuthContext,
        payload: EntityFxPolicyUpsertRequest,
    ) -> tuple[EntityFxPolicyResponse, bool]:
        AuthorizationService.authorize(ctx, required_permission="fx:policy_manage")
        firm_id, membership_id = self._require_firm(ctx)

        with tenant_session(self._session_factory, firm_id) as ts:
            if payload.client_id is not None:
                client = ClientRepository(ts, firm_id).get_by_id(payload.client_id)
                if client is None or client.status == "archived":
                    raise NotFoundError("Active client was not found")
                self._assert_client_abac(
                    ts, ctx, firm_id, payload.client_id, require_write=True
                )

            acct_repo = AccountingAccountRepository(ts, firm_id)
            for field_name, gl_id in (
                ("default_unrealized_fx_gl_account_id", payload.default_unrealized_fx_gl_account_id),
                ("default_realized_fx_gl_account_id", payload.default_realized_fx_gl_account_id),
                ("default_oci_translation_gl_account_id", payload.default_oci_translation_gl_account_id),
                ("default_oci_non_monetary_gl_account_id", payload.default_oci_non_monetary_gl_account_id),
                ("default_rounding_gl_account_id", payload.default_rounding_gl_account_id),
            ):
                if gl_id is None:
                    continue
                coa = acct_repo.get_coa_by_id(gl_id)
                if coa is None:
                    raise ValidationError(f"{field_name} references a missing GL account")
                if payload.client_id is not None and coa.client_id != payload.client_id:
                    raise ValidationError(f"{field_name} must belong to the specified client")

            repo = FxPolicyRepository(ts, firm_id)
            existing = (
                repo.get_client_override(payload.client_id, for_update=True)
                if payload.client_id is not None
                else repo.get_firm_default(for_update=True)
            )
            created = existing is None
            prev_state = None
            if existing is None:
                policy = repo.create_policy(
                    client_id=payload.client_id,
                    allow_legacy_single_sided_posting=payload.allow_legacy_single_sided_posting,
                    revaluation_reversal_policy=payload.revaluation_reversal_policy,
                    non_monetary_fx_oci_enabled=payload.non_monetary_fx_oci_enabled,
                    spot_rate_max_age_hours=payload.spot_rate_max_age_hours,
                    closing_rate_max_age_hours=payload.closing_rate_max_age_hours,
                    preferred_rate_source=payload.preferred_rate_source,
                    allow_inverse_rates=payload.allow_inverse_rates,
                    allow_cross_currency_gl_posting=payload.allow_cross_currency_gl_posting,
                    rounding_policy=payload.rounding_policy,
                    max_rounding_residual_abs=payload.max_rounding_residual_abs,
                    require_revaluation_before_close=payload.require_revaluation_before_close,
                    auto_post_requires_approval=payload.auto_post_requires_approval,
                    income_expense_translation_method=payload.income_expense_translation_method,
                    hyperinflation_flag=payload.hyperinflation_flag,
                    default_unrealized_fx_gl_account_id=payload.default_unrealized_fx_gl_account_id,
                    default_realized_fx_gl_account_id=payload.default_realized_fx_gl_account_id,
                    default_oci_translation_gl_account_id=payload.default_oci_translation_gl_account_id,
                    default_oci_non_monetary_gl_account_id=payload.default_oci_non_monetary_gl_account_id,
                    default_rounding_gl_account_id=payload.default_rounding_gl_account_id,
                    updated_by_membership_id=membership_id,
                )
            else:
                prev_state = {
                    "version": existing.version,
                    "allow_legacy_single_sided_posting": existing.allow_legacy_single_sided_posting,
                    "revaluation_reversal_policy": existing.revaluation_reversal_policy,
                    "non_monetary_fx_oci_enabled": existing.non_monetary_fx_oci_enabled,
                    "spot_rate_max_age_hours": existing.spot_rate_max_age_hours,
                    "closing_rate_max_age_hours": existing.closing_rate_max_age_hours,
                    "preferred_rate_source": existing.preferred_rate_source,
                    "allow_inverse_rates": existing.allow_inverse_rates,
                    "allow_cross_currency_gl_posting": existing.allow_cross_currency_gl_posting,
                    "rounding_policy": existing.rounding_policy,
                    "max_rounding_residual_abs": (
                        str(existing.max_rounding_residual_abs)
                        if existing.max_rounding_residual_abs is not None
                        else None
                    ),
                    "require_revaluation_before_close": existing.require_revaluation_before_close,
                    "auto_post_requires_approval": existing.auto_post_requires_approval,
                    "income_expense_translation_method": existing.income_expense_translation_method,
                    "hyperinflation_flag": existing.hyperinflation_flag,
                }
                existing.allow_legacy_single_sided_posting = payload.allow_legacy_single_sided_posting
                existing.revaluation_reversal_policy = payload.revaluation_reversal_policy
                existing.non_monetary_fx_oci_enabled = payload.non_monetary_fx_oci_enabled
                existing.spot_rate_max_age_hours = payload.spot_rate_max_age_hours
                existing.closing_rate_max_age_hours = payload.closing_rate_max_age_hours
                existing.preferred_rate_source = payload.preferred_rate_source
                existing.allow_inverse_rates = payload.allow_inverse_rates
                existing.allow_cross_currency_gl_posting = payload.allow_cross_currency_gl_posting
                existing.rounding_policy = payload.rounding_policy
                existing.max_rounding_residual_abs = payload.max_rounding_residual_abs
                existing.require_revaluation_before_close = payload.require_revaluation_before_close
                existing.auto_post_requires_approval = payload.auto_post_requires_approval
                existing.income_expense_translation_method = payload.income_expense_translation_method
                existing.hyperinflation_flag = payload.hyperinflation_flag
                existing.default_unrealized_fx_gl_account_id = payload.default_unrealized_fx_gl_account_id
                existing.default_realized_fx_gl_account_id = payload.default_realized_fx_gl_account_id
                existing.default_oci_translation_gl_account_id = payload.default_oci_translation_gl_account_id
                existing.default_oci_non_monetary_gl_account_id = payload.default_oci_non_monetary_gl_account_id
                existing.default_rounding_gl_account_id = payload.default_rounding_gl_account_id
                existing.updated_by_membership_id = membership_id
                existing.version += 1
                ts.flush()
                policy = existing

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=membership_id,
                actor_role=ctx.active_role_code or "member",
                action="fx.policy_created" if created else "fx.policy_updated",
                entity_type="entity_fx_policy",
                entity_id=policy.id,
                previous_state_ref=prev_state,
                new_state_ref={
                    "client_id": str(policy.client_id) if policy.client_id else None,
                    "version": policy.version,
                    "allow_legacy_single_sided_posting": policy.allow_legacy_single_sided_posting,
                    "revaluation_reversal_policy": policy.revaluation_reversal_policy,
                    "spot_rate_max_age_hours": policy.spot_rate_max_age_hours,
                    "closing_rate_max_age_hours": policy.closing_rate_max_age_hours,
                    "require_revaluation_before_close": policy.require_revaluation_before_close,
                    "auto_post_requires_approval": policy.auto_post_requires_approval,
                    "max_rounding_residual_abs": (
                        str(policy.max_rounding_residual_abs)
                        if policy.max_rounding_residual_abs is not None
                        else None
                    ),
                    "change_reason": payload.change_reason,
                },
            )
            return self._policy_to_response(firm_id, policy.client_id, policy), created

    def update_coa_classification(
        self,
        ctx: AuthContext,
        *,
        coa_id: uuid.UUID,
        payload: ChartOfAccountClassificationUpdateRequest,
    ) -> ChartOfAccountResponse:
        AuthorizationService.authorize(ctx, required_permission="fx:policy_manage")
        firm_id, membership_id = self._require_firm(ctx)
        with tenant_session(self._session_factory, firm_id) as ts:
            coa = AccountingAccountRepository(ts, firm_id).get_coa_by_id(
                coa_id, for_update=True
            )
            if coa is None:
                raise NotFoundError("Chart of accounts entry was not found")
            self._assert_client_abac(ts, ctx, firm_id, coa.client_id, require_write=True)

            prev = {
                "monetary_classification": coa.monetary_classification,
                "fx_revalue_enabled": coa.fx_revalue_enabled,
                "fx_treatment_role": coa.fx_treatment_role,
                "historical_rate_tracking": coa.historical_rate_tracking,
                "is_net_investment_item": coa.is_net_investment_item,
            }
            coa.monetary_classification = payload.monetary_classification
            coa.fx_revalue_enabled = payload.fx_revalue_enabled
            coa.fx_treatment_role = payload.fx_treatment_role
            coa.historical_rate_tracking = payload.historical_rate_tracking
            coa.is_net_investment_item = payload.is_net_investment_item
            ts.flush()

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=membership_id,
                actor_role=ctx.active_role_code or "member",
                action="coa.classification_updated",
                entity_type="chart_of_account",
                entity_id=coa.id,
                previous_state_ref=prev,
                new_state_ref={
                    "monetary_classification": coa.monetary_classification,
                    "fx_revalue_enabled": coa.fx_revalue_enabled,
                    "fx_treatment_role": coa.fx_treatment_role,
                    "historical_rate_tracking": coa.historical_rate_tracking,
                    "is_net_investment_item": coa.is_net_investment_item,
                    "change_reason": payload.change_reason.strip(),
                },
            )
            return ChartOfAccountResponse.model_validate(coa)

    def create_draft_journal(
        self,
        ctx: AuthContext,
        payload: JournalEntryCreateRequest,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[JournalEntryResponse, bool]:
        AuthorizationService.authorize(ctx, required_permission="journals:create")
        firm_id, membership_id = self._require_firm(ctx)
        effective_idem = validate_idempotency_key(idempotency_key or payload.idempotency_key)
        req_hash = canonical_request_hash(payload.model_dump(mode="json"))

        try:
            with tenant_session(self._session_factory, firm_id) as ts:
                idem_repo = IdempotencyRepository(ts, firm_id)
                replay = idem_repo.check_or_raise_conflict(
                    operation="journals.create_draft",
                    idempotency_key=effective_idem,
                    request_hash=req_hash,
                )
                if replay is not None:
                    return JournalEntryResponse.model_validate(replay.response_payload), False

                client = ClientRepository(ts, firm_id).get_by_id(payload.client_id)
                if client is None or client.status in ("archived", "inactive"):
                    raise NotFoundError("Active client was not found")
                self._assert_client_abac(
                    ts, ctx, firm_id, client.id, require_write=True
                )

                period = PeriodRepository(ts, firm_id).get_by_id(payload.period_id)
                if period is None or period.client_id != client.id:
                    raise ValidationError("period_id must exist and belong to the specified client")
                if period.close_status == "closed":
                    raise ConflictError("Cannot create journal entries in a closed period")
                if payload.entry_date < period.start_date or payload.entry_date > period.end_date:
                    raise ValidationError("entry_date must fall within the accounting period date range")

                policy = FxPolicyRepository(ts, firm_id).get_effective_policy(client.id)
                requires_approval = (
                    policy.auto_post_requires_approval if policy is not None else True
                )
                func_cur = client.functional_currency
                acct_repo = AccountingAccountRepository(ts, firm_id)
                fx_repo = FxRepository(ts, firm_id)

                validated_lines: list[dict] = []
                total_fn_dr = Decimal("0.0000")
                total_fn_cr = Decimal("0.0000")

                for idx, line in enumerate(payload.lines, start=1):
                    coa = acct_repo.get_coa_by_id(line.gl_account_id)
                    if coa is None or coa.client_id != client.id:
                        raise ValidationError(
                            f"Line {idx}: gl_account_id must belong to the journal's client"
                        )
                    try:
                        tx_dr = validate_monetary_precision(
                            line.transaction_debit_amount,
                            line.transaction_currency,
                            field_name=f"lines[{idx}].transaction_debit_amount",
                        )
                        tx_cr = validate_monetary_precision(
                            line.transaction_credit_amount,
                            line.transaction_currency,
                            field_name=f"lines[{idx}].transaction_credit_amount",
                        )
                        fn_dr = validate_monetary_precision(
                            line.functional_debit_amount,
                            func_cur,
                            field_name=f"lines[{idx}].functional_debit_amount",
                        )
                        fn_cr = validate_monetary_precision(
                            line.functional_credit_amount,
                            func_cur,
                            field_name=f"lines[{idx}].functional_credit_amount",
                        )
                    except ValueError as exc:
                        raise ValidationError(str(exc)) from exc

                    if line.transaction_currency == func_cur:
                        if tx_dr != fn_dr or tx_cr != fn_cr:
                            raise ValidationError(
                                f"Line {idx}: functional amounts must match transaction amounts when currency equals functional_currency ({func_cur})"
                            )
                        applied_rate = _IDENTITY_RATE
                        conv_dir = "identity"
                        fx_rate_id = None
                        rate_source = line.rate_source
                        rate_type = line.rate_type
                        rate_effective_at = line.rate_effective_at
                    else:
                        if (
                            line.fx_rate_id is None
                            or line.applied_rate is None
                            or line.conversion_direction not in ("direct", "inverse")
                            or not line.rate_source
                            or line.rate_type is None
                            or line.rate_effective_at is None
                        ):
                            raise ValidationError(
                                f"Line {idx}: foreign-currency line ({line.transaction_currency}->{func_cur}) requires fx_rate_id, applied_rate, conversion_direction ('direct'|'inverse'), rate_source, rate_type, and rate_effective_at"
                            )
                        fx_row: FxRate | None = fx_repo.get_rate_by_id(line.fx_rate_id)
                        if fx_row is None:
                            raise NotFoundError(f"Line {idx}: fx_rate_id was not found")
                        # IAS21-AUD-008: Verify fx_rate currency pair matches line (direct or inverse)
                        pair_direct = (
                            fx_row.from_currency == line.transaction_currency
                            and fx_row.to_currency == func_cur
                        )
                        pair_inverse = (
                            fx_row.from_currency == func_cur
                            and fx_row.to_currency == line.transaction_currency
                        )
                        if not (pair_direct or pair_inverse):
                            raise ValidationError(
                                f"Line {idx}: fx_rate_id pair ({fx_row.from_currency}->{fx_row.to_currency}) "
                                f"does not match ({line.transaction_currency}->{func_cur})"
                            )
                        if line.conversion_direction == "direct" and not pair_direct:
                            raise ValidationError(
                                f"Line {idx}: conversion_direction='direct' mismatches inverse fx_rate_id"
                            )
                        if line.conversion_direction == "inverse" and not pair_inverse:
                            raise ValidationError(
                                f"Line {idx}: conversion_direction='inverse' mismatches direct fx_rate_id"
                            )
                        applied_rate = line.applied_rate
                        conv_dir = line.conversion_direction
                        fx_rate_id = fx_row.id
                        rate_source = line.rate_source.strip()
                        rate_type = line.rate_type
                        rate_effective_at = line.rate_effective_at

                    if line.historical_fx_rate_id is not None:
                        hist_row = fx_repo.get_rate_by_id(line.historical_fx_rate_id)
                        if hist_row is None:
                            raise NotFoundError(
                                f"Line {idx}: historical_fx_rate_id was not found"
                            )

                    if (
                        line.oci_or_pnl == "oci"
                        and coa.monetary_classification == "monetary"
                        and not coa.is_net_investment_item
                    ):
                        raise PolicyViolationError(
                            f"Line {idx}: monetary FX differences default to P&L (IAS 21.28); OCI is only permitted for net-investment items or non-monetary OCI items"
                        )

                    total_fn_dr += fn_dr
                    total_fn_cr += fn_cr
                    validated_lines.append(
                        {
                            "line_number": idx,
                            "gl_account_id": coa.id,
                            "transaction_id": line.transaction_id,
                            "transaction_currency": line.transaction_currency,
                            "transaction_debit_amount": tx_dr,
                            "transaction_credit_amount": tx_cr,
                            "functional_debit_amount": fn_dr,
                            "functional_credit_amount": fn_cr,
                            "fx_rate_id": fx_rate_id,
                            "applied_rate": applied_rate,
                            "conversion_direction": conv_dir,
                            "rate_source": rate_source,
                            "rate_type": rate_type,
                            "rate_effective_at": rate_effective_at,
                            "historical_fx_rate_id": line.historical_fx_rate_id,
                            "historical_applied_rate": line.historical_applied_rate,
                            "fx_snapshot_id": line.fx_snapshot_id,
                            "oci_or_pnl": line.oci_or_pnl,
                            "is_monetary_line": (
                                coa.monetary_classification == "monetary"
                                if coa.monetary_classification != "unclassified"
                                else None
                            ),
                            "is_rounding_plug": line.is_rounding_plug,
                        }
                    )

                if total_fn_dr != total_fn_cr or total_fn_dr <= Decimal("0"):
                    raise ValidationError(
                        f"Journal is unbalanced in functional currency ({func_cur}): debit={total_fn_dr}, credit={total_fn_cr}"
                    )

                j_repo = JournalRepository(ts, firm_id)
                je = j_repo.create_journal(
                    client_id=client.id,
                    period_id=period.id,
                    journal_ref=payload.journal_ref,
                    idempotency_key=effective_idem,
                    entry_kind=payload.entry_kind,
                    entry_date=payload.entry_date,
                    description=payload.description,
                    functional_currency=func_cur,
                    total_functional_debit=total_fn_dr,
                    total_functional_credit=total_fn_cr,
                    requires_approval=requires_approval,
                    is_legacy_single_sided=False,
                    created_by_membership_id=membership_id,
                    source_object_type=payload.source_object_type,
                    source_object_id=payload.source_object_id,
                    status="draft",
                )
                created_lines = [
                    j_repo.add_line(journal_entry=je, **ln, status="draft")
                    for ln in validated_lines
                ]
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="journal.draft_created",
                    entity_type="journal_entry",
                    entity_id=je.id,
                    new_state_ref={
                        "client_id": str(je.client_id),
                        "period_id": str(je.period_id),
                        "journal_ref": je.journal_ref,
                        "entry_kind": je.entry_kind,
                        "functional_currency": je.functional_currency,
                        "total_functional_debit": str(je.total_functional_debit),
                        "total_functional_credit": str(je.total_functional_credit),
                        "requires_approval": je.requires_approval,
                        "line_count": len(created_lines),
                    },
                )
                resp = self._journal_to_response(je, created_lines)
                idem_repo.save_record(
                    operation="journals.create_draft",
                    idempotency_key=effective_idem,
                    request_hash=req_hash,
                    resource_type="journal_entry",
                    resource_id=je.id,
                    status_code=201,
                    response_payload=resp.model_dump(mode="json"),
                )
                return resp, True
        except IntegrityError as exc:
            raise ConflictError("Journal reference or idempotency key already exists") from exc

    def get_journal(
        self, ctx: AuthContext, *, journal_id: uuid.UUID
    ) -> JournalEntryResponse:
        AuthorizationService.authorize(ctx, required_permission="journals:read")
        firm_id, _ = self._require_firm(ctx)
        with tenant_session(self._session_factory, firm_id) as ts:
            j_repo = JournalRepository(ts, firm_id)
            je = j_repo.get_by_id(journal_id)
            if je is None:
                raise NotFoundError("Journal entry was not found")
            self._assert_client_abac(ts, ctx, firm_id, je.client_id, require_write=False)
            lines = j_repo.list_lines(je.id)
            return self._journal_to_response(je, lines)

    def list_journals(
        self,
        ctx: AuthContext,
        *,
        client_id: uuid.UUID | None = None,
        period_id: uuid.UUID | None = None,
        status: str | None = None,
        entry_kind: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[JournalEntryResponse], int]:
        AuthorizationService.authorize(ctx, required_permission="journals:read")
        firm_id, membership_id = self._require_firm(ctx)
        with tenant_session(self._session_factory, firm_id) as ts:
            enforce_abac = self._should_enforce_client_abac(ts, ctx, firm_id)
            if client_id is not None:
                self._assert_client_abac(ts, ctx, firm_id, client_id, require_write=False)
            j_repo = JournalRepository(ts, firm_id)
            rows, total = j_repo.list_journals_paginated(
                client_id=client_id,
                period_id=period_id,
                status=status,
                entry_kind=entry_kind,
                enforce_client_grants=enforce_abac,
                actor_membership_id=membership_id,
                offset=offset,
                limit=limit,
            )
            return [JournalEntryResponse.model_validate(je) for je in rows], total

    # ---- Phase 3: Initial Recognition (automatic spot-rate conversion + D7/D8 rounding plug) ----

    def recognize_journal(
        self,
        ctx: AuthContext,
        payload: InitialRecognitionRequest,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[JournalEntryResponse, bool]:
        AuthorizationService.authorize(ctx, required_permission="journals:create")
        firm_id, membership_id = self._require_firm(ctx)
        effective_idem = validate_idempotency_key(idempotency_key or payload.idempotency_key)
        req_hash = canonical_request_hash(payload.model_dump(mode="json"))

        try:
            with tenant_session(self._session_factory, firm_id) as ts:
                idem_repo = IdempotencyRepository(ts, firm_id)
                replay = idem_repo.check_or_raise_conflict(
                    operation="journals.recognize",
                    idempotency_key=effective_idem,
                    request_hash=req_hash,
                )
                if replay is not None:
                    return JournalEntryResponse.model_validate(replay.response_payload), False

                resp = self._build_recognized_journal_in_session(
                    ts,
                    ctx=ctx,
                    firm_id=firm_id,
                    membership_id=membership_id,
                    payload=payload,
                    effective_idem=effective_idem,
                )
                idem_repo.save_record(
                    operation="journals.recognize",
                    idempotency_key=effective_idem,
                    request_hash=req_hash,
                    resource_type="journal_entry",
                    resource_id=resp.id,
                    status_code=201,
                    response_payload=resp.model_dump(mode="json"),
                )
                return resp, True
        except IntegrityError as exc:
            raise ConflictError("Journal reference or idempotency key already exists") from exc

    def _build_recognized_journal_in_session(
        self,
        ts: Session,
        *,
        ctx: AuthContext,
        firm_id: uuid.UUID,
        membership_id: uuid.UUID,
        payload: InitialRecognitionRequest,
        effective_idem: str,
        supersedes_journal_entry_id: uuid.UUID | None = None,
        entry_kind: str = "initial_recognition",
    ) -> JournalEntryResponse:
        client = ClientRepository(ts, firm_id).get_by_id(payload.client_id)
        if client is None or client.status in ("archived", "inactive"):
            raise NotFoundError("Active client was not found")
        self._assert_client_abac(ts, ctx, firm_id, client.id, require_write=True)

        period = PeriodRepository(ts, firm_id).get_by_id(payload.period_id)
        if period is None or period.client_id != client.id:
            raise ValidationError("period_id must exist and belong to the specified client")
        if period.close_status == "closed":
            raise ConflictError("Cannot recognize journal entries in a closed period")
        if payload.transaction_date < period.start_date or payload.transaction_date > period.end_date:
            raise ValidationError("transaction_date must fall within the accounting period date range")

        policy = FxPolicyRepository(ts, firm_id).get_effective_policy(client.id)
        requires_approval = policy.auto_post_requires_approval if policy is not None else True
        allow_cross_ccy = policy.allow_cross_currency_gl_posting if policy is not None else True
        allow_inv = (
            payload.allow_inverse
            if payload.allow_inverse is not None
            else (policy.allow_inverse_rates if policy is not None else True)
        )
        pref_source = (
            payload.rate_source
            if payload.rate_source is not None
            else (policy.preferred_rate_source if policy is not None else None)
        )
        max_age = (
            payload.max_age_hours
            if payload.max_age_hours is not None
            else (policy.spot_rate_max_age_hours if policy is not None else 72)
        )
        rounding_mode = rounding_mode_from_policy(
            policy.rounding_policy if policy is not None else "ROUND_HALF_UP"
        )
        rounding_gl_id = policy.default_rounding_gl_account_id if policy is not None else None
        max_abs_plug = policy.max_rounding_residual_abs if policy is not None else None

        as_of = payload.as_of or datetime(
            payload.transaction_date.year,
            payload.transaction_date.month,
            payload.transaction_date.day,
            23,
            59,
            59,
            tzinfo=timezone.utc,
        )
        func_cur = client.functional_currency
        acct_repo = AccountingAccountRepository(ts, firm_id)
        fx_repo = FxRepository(ts, firm_id)

        prepared_lines: list[dict] = []
        total_fn_dr = Decimal("0.0000")
        total_fn_cr = Decimal("0.0000")
        fx_cache: dict[str, tuple[FxRate, str, Decimal]] = {}
        converted_line_count = 0

        for idx, line in enumerate(payload.lines, start=1):
            coa = acct_repo.get_coa_by_id(line.gl_account_id)
            if coa is None or coa.client_id != client.id:
                raise ValidationError(f"Line {idx}: gl_account_id must belong to the client")
            if coa.currency != line.transaction_currency:
                if not (allow_cross_ccy and coa.currency == func_cur):
                    raise ValidationError(
                        f"Line {idx}: GL account currency ({coa.currency}) does not permit posting in {line.transaction_currency}"
                    )
            try:
                tx_dr = validate_monetary_precision(
                    line.debit_amount, line.transaction_currency, field_name=f"lines[{idx}].debit_amount"
                )
                tx_cr = validate_monetary_precision(
                    line.credit_amount, line.transaction_currency, field_name=f"lines[{idx}].credit_amount"
                )
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc

            if (
                line.oci_or_pnl == "oci"
                and coa.monetary_classification == "monetary"
                and not coa.is_net_investment_item
            ):
                raise PolicyViolationError(
                    f"Line {idx}: monetary FX differences default to P&L (IAS 21.28); OCI restricted to net-investment items"
                )

            if line.transaction_currency == func_cur:
                fn_dr = quantize_for_currency(tx_dr, func_cur, rounding=rounding_mode)
                fn_cr = quantize_for_currency(tx_cr, func_cur, rounding=rounding_mode)
                fx_rate_id = None
                applied_rate = _IDENTITY_RATE
                conv_dir = "identity"
                rate_source = None
                rate_type = None
                rate_eff = None
            else:
                converted_line_count += 1
                cached = fx_cache.get(line.transaction_currency)
                if cached is None:
                    cached = FxConversionService._select_rate_and_direction(
                        fx_repo,
                        from_currency=line.transaction_currency,
                        to_currency=func_cur,
                        as_of=as_of,
                        rate_source=pref_source,
                        rate_type=payload.rate_type,
                        allow_inverse=allow_inv,
                        max_age_hours=max_age,
                    )
                    fx_cache[line.transaction_currency] = cached
                chosen, conv_dir, applied_rate = cached
                rate_dec = Decimal(chosen.exchange_rate)
                raw_dr = (tx_dr * rate_dec) if conv_dir == "direct" else (tx_dr / rate_dec)
                raw_cr = (tx_cr * rate_dec) if conv_dir == "direct" else (tx_cr / rate_dec)
                fn_dr = quantize_for_currency(raw_dr, func_cur, rounding=rounding_mode) if tx_dr > 0 else Decimal("0.0000")
                fn_cr = quantize_for_currency(raw_cr, func_cur, rounding=rounding_mode) if tx_cr > 0 else Decimal("0.0000")
                fx_rate_id = chosen.id
                rate_source = chosen.rate_source
                rate_type = chosen.rate_type
                rate_eff = chosen.effective_at

            total_fn_dr += fn_dr
            total_fn_cr += fn_cr
            prepared_lines.append(
                {
                    "line_number": idx,
                    "gl_account_id": coa.id,
                    "transaction_id": line.transaction_id,
                    "transaction_currency": line.transaction_currency,
                    "transaction_debit_amount": tx_dr,
                    "transaction_credit_amount": tx_cr,
                    "functional_debit_amount": fn_dr,
                    "functional_credit_amount": fn_cr,
                    "fx_rate_id": fx_rate_id,
                    "applied_rate": applied_rate,
                    "conversion_direction": conv_dir,
                    "rate_source": rate_source,
                    "rate_type": rate_type,
                    "rate_effective_at": rate_eff,
                    "historical_fx_rate_id": (fx_rate_id if coa.historical_rate_tracking else None),
                    "historical_applied_rate": (applied_rate if coa.historical_rate_tracking else None),
                    "fx_snapshot_id": None,
                    "oci_or_pnl": line.oci_or_pnl,
                    "is_monetary_line": (
                        coa.monetary_classification == "monetary"
                        if coa.monetary_classification != "unclassified"
                        else None
                    ),
                    "is_rounding_plug": False,
                }
            )

        # D8: Dual-capped explicit rounding-variance plug line
        residual = total_fn_dr - total_fn_cr
        if residual != Decimal("0.0000"):
            abs_res = abs(residual)
            math_cap = currency_quantum(func_cur) * Decimal(max(1, converted_line_count))
            if converted_line_count == 0:
                raise ValidationError(
                    f"Same-currency journal is unbalanced in {func_cur}: debit={total_fn_dr}, credit={total_fn_cr}"
                )
            if abs_res > math_cap:
                raise ValidationError(
                    f"FX rounding residual ({abs_res} {func_cur}) exceeds mathematical line-count cap ({math_cap} {func_cur})"
                )
            if max_abs_plug is not None and abs_res > Decimal(max_abs_plug):
                raise ValidationError(
                    f"FX rounding residual ({abs_res} {func_cur}) exceeds policy max_rounding_residual_abs ({max_abs_plug} {func_cur})"
                )
            if rounding_gl_id is None:
                raise ValidationError(
                    f"FX conversion produced a rounding residual of {residual} {func_cur}, "
                    "but no default_rounding_gl_account_id is configured on entity_fx_policies"
                )
            plug_coa = acct_repo.get_coa_by_id(rounding_gl_id)
            if plug_coa is None or plug_coa.client_id != client.id:
                raise ValidationError("Configured default_rounding_gl_account_id does not belong to this client")

            plug_dr = abs_res if residual < 0 else Decimal("0.0000")
            plug_cr = abs_res if residual > 0 else Decimal("0.0000")
            prepared_lines.append(
                {
                    "line_number": len(prepared_lines) + 1,
                    "gl_account_id": plug_coa.id,
                    "transaction_id": None,
                    "transaction_currency": func_cur,
                    "transaction_debit_amount": plug_dr,
                    "transaction_credit_amount": plug_cr,
                    "functional_debit_amount": plug_dr,
                    "functional_credit_amount": plug_cr,
                    "fx_rate_id": None,
                    "applied_rate": _IDENTITY_RATE,
                    "conversion_direction": "identity",
                    "rate_source": None,
                    "rate_type": None,
                    "rate_effective_at": None,
                    "historical_fx_rate_id": None,
                    "historical_applied_rate": None,
                    "fx_snapshot_id": None,
                    "oci_or_pnl": "pnl",
                    "is_monetary_line": False,
                    "is_rounding_plug": True,
                }
            )
            total_fn_dr += plug_dr
            total_fn_cr += plug_cr

        j_repo = JournalRepository(ts, firm_id)
        je = j_repo.create_journal(
            client_id=client.id,
            period_id=period.id,
            journal_ref=payload.journal_ref,
            idempotency_key=effective_idem,
            entry_kind=entry_kind,
            entry_date=payload.transaction_date,
            description=payload.description,
            functional_currency=func_cur,
            total_functional_debit=total_fn_dr,
            total_functional_credit=total_fn_cr,
            requires_approval=requires_approval,
            is_legacy_single_sided=False,
            created_by_membership_id=membership_id,
            source_object_type=payload.source_object_type,
            source_object_id=payload.source_object_id,
            supersedes_journal_entry_id=supersedes_journal_entry_id,
            status="draft",
        )
        created_lines = [j_repo.add_line(journal_entry=je, **ln, status="draft") for ln in prepared_lines]
        AuditService.record_firm_audit_event(
            ts,
            firm_id=firm_id,
            actor_user_id=ctx.user_id,
            actor_membership_id=membership_id,
            actor_role=ctx.active_role_code or "member",
            action="journal.recognized",
            entity_type="journal_entry",
            entity_id=je.id,
            new_state_ref={
                "client_id": str(je.client_id),
                "journal_ref": je.journal_ref,
                "functional_currency": je.functional_currency,
                "total_functional_debit": str(je.total_functional_debit),
                "rounding_plug_applied": residual != Decimal("0.0000"),
                "rounding_residual": str(residual),
                "requires_approval": je.requires_approval,
                "line_count": len(created_lines),
            },
        )
        return self._journal_to_response(je, created_lines)

    # ---- Phase 6: Journal Lifecycle, Maker-Checker Approval, Reversals & Supersession ----

    def submit_journal_for_approval(
        self,
        ctx: AuthContext,
        *,
        journal_id: uuid.UUID,
        payload: JournalSubmitRequest,
    ) -> JournalEntryResponse:
        AuthorizationService.authorize(ctx, required_permission="journals:create")
        firm_id, membership_id = self._require_firm(ctx)
        with tenant_session(self._session_factory, firm_id) as ts:
            j_repo = JournalRepository(ts, firm_id)
            je = j_repo.get_by_id(journal_id, for_update=True)
            if je is None:
                raise NotFoundError("Journal entry was not found")
            self._assert_client_abac(ts, ctx, firm_id, je.client_id, require_write=True)
            if je.status != "draft":
                raise ConflictError(f"Only 'draft' journals can be submitted (current: '{je.status}')")
            period = PeriodRepository(ts, firm_id).get_by_id(je.period_id)
            if period is None or period.close_status == "closed":
                raise ConflictError("Cannot submit journal entries in a closed period")

            je.status = "pending_approval"
            ts.flush()
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=membership_id,
                actor_role=ctx.active_role_code or "member",
                action="journal.submitted_for_approval",
                entity_type="journal_entry",
                entity_id=je.id,
                previous_state_ref={"status": "draft"},
                new_state_ref={"status": "pending_approval", "notes": payload.notes},
            )
            return self._journal_to_response(je, j_repo.list_lines(je.id))

    def approve_and_post_journal(
        self,
        ctx: AuthContext,
        *,
        journal_id: uuid.UUID,
        payload: JournalApproveRequest,
    ) -> JournalEntryResponse:
        AuthorizationService.authorize(ctx, required_permission="journals:post")
        firm_id, membership_id = self._require_firm(ctx)
        with tenant_session(self._session_factory, firm_id) as ts:
            acquire_advisory_lock(ts, f"clientvault.journal.{firm_id}.{journal_id}")
            j_repo = JournalRepository(ts, firm_id)
            je = j_repo.get_by_id(journal_id, for_update=True)
            if je is None:
                raise NotFoundError("Journal entry was not found")
            self._assert_client_abac(ts, ctx, firm_id, je.client_id, require_write=True)
            if je.status not in ("draft", "pending_approval"):
                raise ConflictError(
                    f"Journal in status '{je.status}' cannot be posted"
                )
            if je.requires_approval and je.created_by_membership_id == membership_id:
                raise PolicyViolationError(
                    "Segregation of duties violation: creator cannot approve and post their own journal entry"
                )
            period = PeriodRepository(ts, firm_id).get_by_id(je.period_id)
            if period is None or period.close_status == "closed":
                raise ConflictError("Cannot post journal entries into a closed period")

            now = datetime.now(timezone.utc)
            prev_status = je.status
            lines = j_repo.list_lines(je.id)
            if not je.is_legacy_single_sided and len(lines) < 2:
                raise ValidationError("Posted double-entry journal requires at least 2 lines")

            je.approved_by_membership_id = membership_id
            je.approval_rationale = payload.decision_rationale.strip()
            je.posted_at = now
            je.status = "posted"
            for ln in lines:
                ln.status = "posted"
                ln.approved_by_membership_id = membership_id

            if je.requires_approval:
                ts.add(
                    ApprovalDecision(
                        firm_id=firm_id,
                        client_id=je.client_id,
                        period_id=je.period_id,
                        target_type="journal_entry",
                        ledger_entry_id=lines[0].id if lines else None,
                        requested_by_membership_id=je.created_by_membership_id,
                        decided_by_membership_id=membership_id,
                        decision_status="approved",
                        decision_rationale=payload.decision_rationale.strip(),
                        decided_at=now,
                    )
                )
            ts.flush()
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=membership_id,
                actor_role=ctx.active_role_code or "partner_approver",
                action="journal.posted",
                entity_type="journal_entry",
                entity_id=je.id,
                previous_state_ref={"status": prev_status},
                new_state_ref={
                    "status": "posted",
                    "approved_by_membership_id": str(membership_id),
                    "total_functional_debit": str(je.total_functional_debit),
                    "total_functional_credit": str(je.total_functional_credit),
                    "requires_approval": je.requires_approval,
                },
            )
            return self._journal_to_response(je, lines)

    def reverse_journal(
        self,
        ctx: AuthContext,
        *,
        journal_id: uuid.UUID,
        payload: JournalReverseRequest,
        idempotency_key: str | None = None,
    ) -> tuple[JournalEntryResponse, bool]:
        AuthorizationService.authorize(ctx, required_permission="journals:reverse")
        firm_id, membership_id = self._require_firm(ctx)
        effective_idem = validate_idempotency_key(idempotency_key or payload.idempotency_key)
        req_hash = canonical_request_hash(
            {"journal_id": str(journal_id), **payload.model_dump(mode="json")}
        )
        try:
            with tenant_session(self._session_factory, firm_id) as ts:
                idem_repo = IdempotencyRepository(ts, firm_id)
                replay = idem_repo.check_or_raise_conflict(
                    operation="journals.reverse",
                    idempotency_key=effective_idem,
                    request_hash=req_hash,
                )
                if replay is not None:
                    return JournalEntryResponse.model_validate(replay.response_payload), False

                rev_resp = self._reverse_journal_in_session(
                    ts,
                    ctx=ctx,
                    firm_id=firm_id,
                    membership_id=membership_id,
                    journal_id=journal_id,
                    payload=payload,
                    effective_idem=effective_idem,
                )
                idem_repo.save_record(
                    operation="journals.reverse",
                    idempotency_key=effective_idem,
                    request_hash=req_hash,
                    resource_type="journal_entry",
                    resource_id=rev_resp.id,
                    status_code=201,
                    response_payload=rev_resp.model_dump(mode="json"),
                )
                return rev_resp, True
        except IntegrityError as exc:
            raise ConflictError("Duplicate reversal journal detected") from exc

    def _reverse_journal_in_session(
        self,
        ts: Session,
        *,
        ctx: AuthContext,
        firm_id: uuid.UUID,
        membership_id: uuid.UUID,
        journal_id: uuid.UUID,
        payload: JournalReverseRequest,
        effective_idem: str,
        mark_original_status: str = "reversed",
    ) -> JournalEntryResponse:
        acquire_advisory_lock(ts, f"clientvault.journal_reverse.{firm_id}.{journal_id}")
        j_repo = JournalRepository(ts, firm_id)
        orig = j_repo.get_by_id(journal_id, for_update=True)
        if orig is None:
            raise NotFoundError("Journal entry was not found")
        self._assert_client_abac(ts, ctx, firm_id, orig.client_id, require_write=True)
        if orig.status != "posted":
            raise ConflictError(f"Only 'posted' journals can be reversed (current: '{orig.status}')")

        target_period_id = payload.reversal_period_id or orig.period_id
        period = PeriodRepository(ts, firm_id).get_by_id(target_period_id)
        if period is None or period.client_id != orig.client_id:
            raise ValidationError("reversal_period_id must belong to the journal's client")
        if period.close_status == "closed":
            raise ConflictError("Cannot post reversal journal into a closed period")
        if payload.reversal_date < period.start_date or payload.reversal_date > period.end_date:
            raise ValidationError("reversal_date must fall within the target reversal period")

        orig_lines = j_repo.list_lines(orig.id)
        # IAS21-AUD-009: Block reversing an originating journal while active settlements reference its lines
        if orig_lines:
            orig_line_ids = [ol.id for ol in orig_lines]
            active_settle = ts.execute(
                select(SettlementAllocation.id)
                .join(
                    JournalEntry,
                    (JournalEntry.firm_id == SettlementAllocation.firm_id)
                    & (JournalEntry.id == SettlementAllocation.settlement_journal_entry_id),
                )
                .where(
                    SettlementAllocation.firm_id == firm_id,
                    SettlementAllocation.origin_ledger_entry_id.in_(orig_line_ids),
                    JournalEntry.status != "reversed",
                )
            ).scalars().first()
            if active_settle is not None:
                raise ConflictError(
                    "Cannot reverse journal entry while active settlement allocations reference its ledger lines; reverse the settlements first"
                )
        policy = FxPolicyRepository(ts, firm_id).get_effective_policy(orig.client_id)
        requires_approval = (
            False
            if payload.auto_post and not (policy.auto_post_requires_approval if policy is not None else True)
            else (policy.auto_post_requires_approval if policy is not None else True)
        )
        now = datetime.now(timezone.utc)
        post_now = payload.auto_post and not requires_approval
        rev_status = "posted" if post_now else "draft"

        rev_je = j_repo.create_journal(
            client_id=orig.client_id,
            period_id=period.id,
            journal_ref=f"REV-{orig.journal_ref[:110]}",
            idempotency_key=effective_idem,
            entry_kind=payload.entry_kind,
            entry_date=payload.reversal_date,
            description=f"Reversal of {orig.journal_ref}: {payload.reversal_reason.strip()}",
            functional_currency=orig.functional_currency,
            total_functional_debit=orig.total_functional_credit,
            total_functional_credit=orig.total_functional_debit,
            requires_approval=requires_approval,
            is_legacy_single_sided=orig.is_legacy_single_sided,
            reverses_journal_entry_id=orig.id,
            created_by_membership_id=membership_id,
            approved_by_membership_id=membership_id if post_now else None,
            approval_rationale=payload.reversal_reason.strip() if post_now else None,
            posted_at=now if post_now else None,
            status=rev_status,
        )
        rev_lines = []
        for idx, ol in enumerate(orig_lines, start=1):
            rl = j_repo.add_line(
                journal_entry=rev_je,
                line_number=idx,
                gl_account_id=ol.gl_account_id,
                transaction_id=ol.transaction_id,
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
                historical_fx_rate_id=ol.historical_fx_rate_id,
                historical_applied_rate=ol.historical_applied_rate,
                fx_snapshot_id=ol.fx_snapshot_id,
                oci_or_pnl=ol.oci_or_pnl,
                is_monetary_line=ol.is_monetary_line,
                is_rounding_plug=ol.is_rounding_plug,
                status=rev_status,
                approved_by_membership_id=membership_id if post_now else None,
            )
            rl.reverses_entry_id = ol.id
            rev_lines.append(rl)

        orig.status = mark_original_status
        ts.flush()
        AuditService.record_firm_audit_event(
            ts,
            firm_id=firm_id,
            actor_user_id=ctx.user_id,
            actor_membership_id=membership_id,
            actor_role=ctx.active_role_code or "member",
            action="journal.reversed",
            entity_type="journal_entry",
            entity_id=orig.id,
            previous_state_ref={"status": "posted"},
            new_state_ref={
                "status": mark_original_status,
                "reversal_journal_entry_id": str(rev_je.id),
                "reversal_reason": payload.reversal_reason.strip(),
            },
        )
        return self._journal_to_response(rev_je, rev_lines)

    def supersede_journal(
        self,
        ctx: AuthContext,
        *,
        journal_id: uuid.UUID,
        payload: JournalSupersedeRequest,
        idempotency_key: str | None = None,
    ) -> tuple[dict[str, JournalEntryResponse], bool]:
        AuthorizationService.authorize(ctx, required_permission="journals:reverse")
        AuthorizationService.authorize(ctx, required_permission="journals:create")
        firm_id, membership_id = self._require_firm(ctx)
        effective_idem = validate_idempotency_key(idempotency_key or payload.idempotency_key)
        req_hash = canonical_request_hash(
            {"journal_id": str(journal_id), **payload.model_dump(mode="json")}
        )
        with tenant_session(self._session_factory, firm_id) as ts:
            idem_repo = IdempotencyRepository(ts, firm_id)
            replay = idem_repo.check_or_raise_conflict(
                operation="journals.supersede",
                idempotency_key=effective_idem,
                request_hash=req_hash,
            )
            if replay is not None:
                data = replay.response_payload
                return {
                    "reversal_journal": JournalEntryResponse.model_validate(data["reversal_journal"]),
                    "replacement_journal": JournalEntryResponse.model_validate(data["replacement_journal"]),
                }, False

            rev_resp = self._reverse_journal_in_session(
                ts,
                ctx=ctx,
                firm_id=firm_id,
                membership_id=membership_id,
                journal_id=journal_id,
                payload=JournalReverseRequest(
                    reversal_period_id=payload.replacement.period_id,
                    reversal_date=payload.reversal_date,
                    reversal_reason=payload.reason,
                    idempotency_key=f"{effective_idem}-rev",
                    entry_kind="correction",
                    auto_post=False,
                ),
                effective_idem=f"{effective_idem}-rev",
                mark_original_status="superseded",
            )
            repl_resp = self._build_recognized_journal_in_session(
                ts,
                ctx=ctx,
                firm_id=firm_id,
                membership_id=membership_id,
                payload=payload.replacement,
                effective_idem=f"{effective_idem}-repl",
                supersedes_journal_entry_id=journal_id,
                entry_kind="correction",
            )
            result_payload = {
                "reversal_journal": rev_resp.model_dump(mode="json"),
                "replacement_journal": repl_resp.model_dump(mode="json"),
            }
            idem_repo.save_record(
                operation="journals.supersede",
                idempotency_key=effective_idem,
                request_hash=req_hash,
                resource_type="journal_entry",
                resource_id=repl_resp.id,
                status_code=201,
                response_payload=result_payload,
            )
            return {"reversal_journal": rev_resp, "replacement_journal": repl_resp}, True
