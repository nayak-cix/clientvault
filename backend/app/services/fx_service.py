"""Centralized multi-currency FX conversion and immutable translation snapshot service."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import AppSettings
from app.core.currencies import (
    MAX_STORAGE_DECIMAL,
    currency_minor_units,
    quantize_for_currency,
    validate_currency_code,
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
from app.db.models.accounting import AccountingPeriod, Client, Transaction
from app.db.models.fx import FxRate
from app.db.models.governance import SystemConfiguration
from app.db.models.operations import ExceptionRecord, ReconciliationRun
from app.db.models.rag import ClientAccessGrant
from app.db.models.tenant import Firm
from app.db.session import tenant_session
from app.repositories.fx import FxRepository
from app.repositories.idempotency import (
    IdempotencyRepository,
    canonical_request_hash,
    validate_idempotency_key,
)
from app.repositories.rag import ClientAccessGrantRepository
from app.schemas.fx import (
    FxConversionResultResponse,
    FxConvertRequest,
    FxRateCreateRequest,
    FxRateResponse,
    FxScopeChainLeg,
    FxScopeTranslationRequest,
    FxScopeTranslationResponse,
    FxSnapshotCreateRequest,
    FxTranslationSnapshotResponse,
)
from app.security.audit import AuditService
from app.services.auth_service import AuthContext

_APPLIED_RATE_SCALE = Decimal("0.000000000001")
_MAX_APPLIED_RATE = Decimal("999999999999.999999999999")
_ABAC_STRICT_KEY = "rag.abac_strict"
_CLIENT_ABAC_EXEMPT_ROLES = frozenset({"firm_admin", "partner_approver"})


class _FxStaleRateError(ValidationError):
    """Internal ValidationError subtype for stale FX rates so numeric bounds errors never mask as untranslated."""


class _FxNumericBoundaryError(ValidationError):
    """Internal ValidationError subtype for overflow or underflow against database numeric precision."""


class FxConversionService:
    """Tenant-isolated service for immutable FX rates, deterministic Decimal conversions, and provenance snapshots."""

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

    @staticmethod
    def _acquire_snapshot_scope_lock(
        session: Session,
        *,
        firm_id: uuid.UUID,
        source_object_type: str,
        source_object_id: uuid.UUID,
        target_currency: str,
        target_scope: str,
    ) -> None:
        bind = session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            raw_key = f"clientvault.fx_snapshot.{firm_id}.{source_object_type}.{source_object_id}.{target_currency}.{target_scope}"
            digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
            lock_key = int.from_bytes(digest[:8], byteorder="big", signed=True)
            session.execute(
                text("SELECT pg_advisory_xact_lock(CAST(:lock_key AS bigint))"),
                {"lock_key": lock_key},
            )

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
                "Client grant allows read-only access; snapshot creation denied"
            )

    @staticmethod
    def _select_rate_and_direction(
        repo: FxRepository,
        *,
        from_currency: str,
        to_currency: str,
        as_of: datetime,
        rate_source: str | None,
        rate_type: str | None,
        allow_inverse: bool,
        max_age_hours: int | None,
    ) -> tuple[FxRate, str, Decimal]:
        candidates = repo.list_candidate_rates(
            from_currency=from_currency,
            to_currency=to_currency,
            as_of=as_of,
            rate_source=rate_source,
            rate_type=rate_type,
            allow_inverse=allow_inverse,
        )
        if not candidates:
            raise NotFoundError(
                f"No FX rate found for {from_currency}->{to_currency} at or before {as_of.isoformat()}"
            )

        distinct_sources = {r.rate_source for r in candidates}
        if rate_source is None and len(distinct_sources) > 1:
            raise ConflictError(
                f"Ambiguous FX rate sources for {from_currency}->{to_currency}: "
                f"{sorted(distinct_sources)}. Specify rate_source explicitly."
            )

        distinct_types = {r.rate_type for r in candidates}
        if rate_type is None and len(distinct_types) > 1:
            raise ConflictError(
                f"Ambiguous FX rate types for {from_currency}->{to_currency}: "
                f"{sorted(distinct_types)}. Specify rate_type explicitly."
            )

        direct_candidates = [
            r
            for r in candidates
            if r.from_currency == from_currency and r.to_currency == to_currency
        ]
        inverse_candidates = [
            r
            for r in candidates
            if r.from_currency == to_currency and r.to_currency == from_currency
        ]

        if direct_candidates and inverse_candidates:
            latest_direct = direct_candidates[0]
            latest_inverse = inverse_candidates[0]
            d_eff = latest_direct.effective_at if latest_direct.effective_at.tzinfo else latest_direct.effective_at.replace(tzinfo=timezone.utc)
            i_eff = latest_inverse.effective_at if latest_inverse.effective_at.tzinfo else latest_inverse.effective_at.replace(tzinfo=timezone.utc)
            if d_eff == i_eff:
                # FX-AUD-005: Detect conflicting simultaneous reciprocal quotes (>1% inconsistency)
                product = Decimal(latest_direct.exchange_rate) * Decimal(latest_inverse.exchange_rate)
                if abs(product - Decimal("1")) > Decimal("0.01"):
                    raise ConflictError(
                        f"Conflicting reciprocal FX quotes for {from_currency}/{to_currency} at {d_eff.isoformat()}: "
                        f"direct={latest_direct.exchange_rate}, inverse={latest_inverse.exchange_rate} (product={product:.6f})"
                    )
                chosen = latest_direct
                direction = "direct"
            elif d_eff > i_eff:
                chosen = latest_direct
                direction = "direct"
            else:
                chosen = latest_inverse
                direction = "inverse"
        elif direct_candidates:
            chosen = direct_candidates[0]
            direction = "direct"
        else:
            chosen = inverse_candidates[0]
            direction = "inverse"

        eff_at = chosen.effective_at
        if eff_at.tzinfo is None:
            eff_at = eff_at.replace(tzinfo=timezone.utc)
        target_as_of = as_of if as_of.tzinfo is not None else as_of.replace(tzinfo=timezone.utc)

        if max_age_hours is not None and (target_as_of - eff_at) > timedelta(
            hours=max_age_hours
        ):
            raise _FxStaleRateError(
                f"FX rate {chosen.id} from {eff_at.isoformat()} is stale for {target_as_of.isoformat()} (max_age_hours={max_age_hours})"
            )

        rate_dec = Decimal(chosen.exchange_rate)
        if not rate_dec.is_finite() or rate_dec <= Decimal("0"):
            raise _FxNumericBoundaryError("FX exchange_rate must be positive and finite")

        try:
            if direction == "direct":
                applied_rate = rate_dec.quantize(
                    _APPLIED_RATE_SCALE, rounding=ROUND_HALF_UP
                )
            else:
                applied_rate = (Decimal("1") / rate_dec).quantize(
                    _APPLIED_RATE_SCALE, rounding=ROUND_HALF_UP
                )
        except InvalidOperation as exc:
            raise _FxNumericBoundaryError(
                "FX rate exceeds supported Decimal conversion scale"
            ) from exc

        if not applied_rate.is_finite() or applied_rate <= Decimal("0"):
            raise _FxNumericBoundaryError(
                f"Inverse FX rate from {chosen.from_currency}->{chosen.to_currency} ({rate_dec}) underflows minimum supported scale {_APPLIED_RATE_SCALE}"
            )
        if applied_rate > _MAX_APPLIED_RATE:
            raise _FxNumericBoundaryError(
                f"Applied FX rate ({applied_rate}) exceeds maximum supported NUMERIC(24, 12) precision"
            )

        return chosen, direction, applied_rate

    @staticmethod
    def _compute_converted_amount(
        *,
        original_amount: Decimal,
        to_currency: str,
        chosen: FxRate,
        direction: str,
    ) -> Decimal:
        amt = Decimal(original_amount)
        rate_dec = Decimal(chosen.exchange_rate)
        if not amt.is_finite() or not rate_dec.is_finite() or rate_dec <= Decimal("0"):
            raise _FxNumericBoundaryError(
                "FX conversion inputs must be finite and FX rate must be positive"
            )
        try:
            if direction == "direct":
                raw = amt * rate_dec
            else:
                raw = amt / rate_dec
            converted = quantize_for_currency(raw, to_currency)
        except (InvalidOperation, ZeroDivisionError) as exc:
            raise _FxNumericBoundaryError(
                "FX conversion exceeded Decimal arithmetic limits"
            ) from exc

        if not converted.is_finite() or abs(converted) > MAX_STORAGE_DECIMAL:
            raise _FxNumericBoundaryError(
                f"Converted amount ({converted}) exceeds supported NUMERIC(18, 4) storage boundary for currency '{to_currency}'"
            )
        return converted

    def register_rate(
        self,
        ctx: AuthContext,
        payload: FxRateCreateRequest,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[FxRateResponse, bool]:
        firm_id, membership_id = self._require_firm(ctx)
        try:
            from_cur = validate_currency_code(payload.from_currency).code
            to_cur = validate_currency_code(payload.to_currency).code
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        if from_cur == to_cur:
            raise ValidationError("from_currency and to_currency must differ")
        if payload.exchange_rate <= 0 or not payload.exchange_rate.is_finite():
            raise ValidationError("exchange_rate must be positive and finite")

        idem_key = (
            validate_idempotency_key(idempotency_key)
            if idempotency_key is not None
            else None
        )
        req_hash = canonical_request_hash(payload.model_dump(mode="json"))

        with tenant_session(self._session_factory, firm_id) as ts:
            idem_repo = IdempotencyRepository(ts, firm_id)
            if idem_key is not None:
                replay = idem_repo.check_or_raise_conflict(
                    operation="fx.register_rate",
                    idempotency_key=idem_key,
                    request_hash=req_hash,
                )
                if replay is not None:
                    return FxRateResponse.model_validate(replay.response_payload), False

            repo = FxRepository(ts, firm_id)
            rate = repo.create_rate(
                from_currency=payload.from_currency,
                to_currency=payload.to_currency,
                exchange_rate=payload.exchange_rate,
                rate_source=payload.rate_source,
                rate_type=payload.rate_type,
                effective_at=payload.effective_at,
                created_by_membership_id=membership_id,
                notes=payload.notes,
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=membership_id,
                actor_role=ctx.active_role_code or "member",
                action="fx.rate_registered",
                entity_type="fx_rate",
                entity_id=rate.id,
                new_state_ref={
                    "from_currency": rate.from_currency,
                    "to_currency": rate.to_currency,
                    "exchange_rate": str(rate.exchange_rate),
                    "rate_source": rate.rate_source,
                    "rate_type": rate.rate_type,
                    "effective_at": rate.effective_at.isoformat(),
                },
            )
            resp = FxRateResponse.model_validate(rate)
            if idem_key is not None:
                idem_repo.save_record(
                    operation="fx.register_rate",
                    idempotency_key=idem_key,
                    request_hash=req_hash,
                    resource_type="fx_rate",
                    resource_id=rate.id,
                    status_code=201,
                    response_payload=resp.model_dump(mode="json"),
                )
            return resp, True

    def list_rates(
        self,
        ctx: AuthContext,
        *,
        from_currency: str | None = None,
        to_currency: str | None = None,
        rate_source: str | None = None,
        rate_type: str | None = None,
        as_of: datetime | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[FxRateResponse], int]:
        firm_id, _ = self._require_firm(ctx)
        try:
            norm_from = (
                validate_currency_code(from_currency).code
                if from_currency is not None
                else None
            )
            norm_to = (
                validate_currency_code(to_currency).code
                if to_currency is not None
                else None
            )
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        with tenant_session(self._session_factory, firm_id) as ts:
            rows, total = FxRepository(ts, firm_id).list_rates(
                from_currency=norm_from,
                to_currency=norm_to,
                rate_source=rate_source,
                rate_type=rate_type,
                as_of=as_of,
                offset=offset,
                limit=limit,
            )
            return [FxRateResponse.model_validate(r) for r in rows], total

    def convert_amount(
        self, ctx: AuthContext, payload: FxConvertRequest
    ) -> FxConversionResultResponse:
        firm_id, _ = self._require_firm(ctx)
        try:
            from_cur = validate_currency_code(payload.from_currency).code
            to_cur = validate_currency_code(payload.to_currency).code
            amount = validate_monetary_precision(payload.amount, from_cur, field_name="amount")
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        as_of = payload.as_of or datetime.now(timezone.utc)

        if from_cur == to_cur:
            return FxConversionResultResponse(
                original_amount=amount,
                original_currency=from_cur,
                target_currency=to_cur,
                target_minor_units=currency_minor_units(to_cur),
                converted_amount=quantize_for_currency(amount, to_cur),
                applied_rate=Decimal("1.000000000000"),
                conversion_direction="identity",
                fx_rate_id=None,
                rate_source=None,
                rate_type=None,
                rate_effective_at=None,
            )

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = FxRepository(ts, firm_id)
            chosen, direction, applied_rate = self._select_rate_and_direction(
                repo,
                from_currency=from_cur,
                to_currency=to_cur,
                as_of=as_of,
                rate_source=payload.rate_source,
                rate_type=payload.rate_type,
                allow_inverse=payload.allow_inverse,
                max_age_hours=payload.max_age_hours,
            )
            converted = self._compute_converted_amount(
                original_amount=amount,
                to_currency=to_cur,
                chosen=chosen,
                direction=direction,
            )
            return FxConversionResultResponse(
                original_amount=amount,
                original_currency=from_cur,
                target_currency=to_cur,
                target_minor_units=currency_minor_units(to_cur),
                converted_amount=converted,
                applied_rate=applied_rate,
                conversion_direction=direction,  # type: ignore[arg-type]
                fx_rate_id=chosen.id,
                rate_source=chosen.rate_source,
                rate_type=chosen.rate_type,
                rate_effective_at=chosen.effective_at,
            )

    def create_snapshot(
        self,
        ctx: AuthContext,
        payload: FxSnapshotCreateRequest,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[FxTranslationSnapshotResponse, bool]:
        firm_id, membership_id = self._require_firm(ctx)
        try:
            target_currency = validate_currency_code(payload.target_currency).code
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        idem_key = (
            validate_idempotency_key(idempotency_key)
            if idempotency_key is not None
            else None
        )
        req_hash = canonical_request_hash(payload.model_dump(mode="json"))

        with tenant_session(self._session_factory, firm_id) as ts:
            # Serialize concurrent snapshot creation/revaluation per logical target scope before idempotency/state checks.
            self._acquire_snapshot_scope_lock(
                ts,
                firm_id=firm_id,
                source_object_type=payload.source_object_type,
                source_object_id=payload.source_object_id,
                target_currency=target_currency,
                target_scope=payload.target_scope,
            )

            idem_repo = IdempotencyRepository(ts, firm_id)
            if idem_key is not None:
                replay = idem_repo.check_or_raise_conflict(
                    operation="fx.create_snapshot",
                    idempotency_key=idem_key,
                    request_hash=req_hash,
                )
                if replay is not None:
                    return (
                        FxTranslationSnapshotResponse.model_validate(
                            replay.response_payload
                        ),
                        False,
                    )

            resolved_client_id = payload.client_id
            orig_amount = payload.original_amount
            orig_currency = (
                validate_currency_code(payload.original_currency).code
                if payload.original_currency
                else None
            )
            source_effective_default: datetime | None = None

            if payload.source_object_type == "transaction":
                tx = ts.execute(
                    select(Transaction).where(
                        Transaction.firm_id == firm_id,
                        Transaction.id == payload.source_object_id,
                    )
                ).scalar_one_or_none()
                if tx is None:
                    raise NotFoundError("Source transaction was not found")
                if resolved_client_id is not None and resolved_client_id != tx.client_id:
                    raise ValidationError("client_id does not match source transaction")
                resolved_client_id = tx.client_id
                if orig_currency is not None and orig_currency != tx.currency:
                    raise ValidationError(
                        "original_currency must match immutable transaction currency"
                    )
                orig_currency = tx.currency
                if orig_amount is not None and Decimal(orig_amount) != Decimal(tx.amount):
                    raise ValidationError(
                        "original_amount must match immutable transaction amount"
                    )
                orig_amount = Decimal(tx.amount)
                source_effective_default = tx.posted_at or datetime(
                    tx.transaction_date.year,
                    tx.transaction_date.month,
                    tx.transaction_date.day,
                    tzinfo=timezone.utc,
                )

            elif payload.source_object_type == "exception":
                ex = ts.execute(
                    select(ExceptionRecord).where(
                        ExceptionRecord.firm_id == firm_id,
                        ExceptionRecord.id == payload.source_object_id,
                    )
                ).scalar_one_or_none()
                if ex is None:
                    raise NotFoundError("Source exception was not found")
                if resolved_client_id is not None and resolved_client_id != ex.client_id:
                    raise ValidationError("client_id does not match source exception")
                resolved_client_id = ex.client_id
                if orig_currency is not None and orig_currency != ex.currency:
                    raise ValidationError(
                        "original_currency must match exception currency"
                    )
                orig_currency = ex.currency
                if orig_amount is not None and Decimal(orig_amount) != Decimal(
                    ex.impact_amount
                ):
                    raise ValidationError(
                        "original_amount must match exception impact_amount"
                    )
                orig_amount = Decimal(ex.impact_amount)

            elif payload.source_object_type == "reconciliation_run":
                run = ts.execute(
                    select(ReconciliationRun).where(
                        ReconciliationRun.firm_id == firm_id,
                        ReconciliationRun.id == payload.source_object_id,
                    )
                ).scalar_one_or_none()
                if run is None:
                    raise NotFoundError("Source reconciliation run was not found")
                if resolved_client_id is not None and resolved_client_id != run.client_id:
                    raise ValidationError("client_id does not match reconciliation run")
                resolved_client_id = run.client_id
                if orig_currency is not None and orig_currency != run.currency:
                    raise ValidationError(
                        f"original_currency ({orig_currency}) must match reconciliation_run currency ({run.currency})"
                    )
                orig_currency = run.currency
                if orig_amount is None:
                    raise ValidationError(
                        "original_amount is required for reconciliation_run snapshots"
                    )
                # FX-AUD-006: Deterministic as_of default from run completion or period end_date
                if run.completed_at is not None:
                    source_effective_default = run.completed_at
                else:
                    run_period = ts.execute(
                        select(AccountingPeriod).where(
                            AccountingPeriod.firm_id == firm_id,
                            AccountingPeriod.id == run.period_id,
                        )
                    ).scalar_one_or_none()
                    if run_period is not None:
                        source_effective_default = datetime(
                            run_period.end_date.year,
                            run_period.end_date.month,
                            run_period.end_date.day,
                            23,
                            59,
                            59,
                            tzinfo=timezone.utc,
                        )

            elif payload.source_object_type == "accounting_period":
                per = ts.execute(
                    select(AccountingPeriod).where(
                        AccountingPeriod.firm_id == firm_id,
                        AccountingPeriod.id == payload.source_object_id,
                    )
                ).scalar_one_or_none()
                if per is None:
                    raise NotFoundError("Source accounting period was not found")
                if resolved_client_id is not None and resolved_client_id != per.client_id:
                    raise ValidationError("client_id does not match accounting period")
                resolved_client_id = per.client_id
                if orig_amount is None or orig_currency is None:
                    raise ValidationError(
                        "original_amount and original_currency are required for accounting_period snapshots"
                    )

            if resolved_client_id is not None:
                client = ts.execute(
                    select(Client).where(
                        Client.firm_id == firm_id, Client.id == resolved_client_id
                    )
                ).scalar_one_or_none()
                if client is None:
                    raise NotFoundError("Client was not found")
                self._assert_client_abac(
                    ts, ctx, firm_id, resolved_client_id, require_write=True
                )

            assert orig_amount is not None and orig_currency is not None
            try:
                orig_amount = validate_monetary_precision(
                    orig_amount, orig_currency, field_name="original_amount"
                )
            except ValueError as exc:
                raise _FxNumericBoundaryError(str(exc)) from exc
            if orig_currency == target_currency:
                raise ValidationError(
                    "FX translation snapshots require distinct original_currency and target_currency"
                )

            repo = FxRepository(ts, firm_id)
            existing = repo.get_latest_snapshot_for_source(
                source_object_type=payload.source_object_type,
                source_object_id=payload.source_object_id,
                target_currency=target_currency,
                target_scope=payload.target_scope,
            )
            if not payload.is_revaluation and existing is not None:
                raise ConflictError(
                    f"Initial FX translation snapshot {existing.id} already exists for this object and target; "
                    "submit an explicit revaluation with is_revaluation=true and supersedes_snapshot_id"
                )

            if payload.supersedes_snapshot_id is not None:
                prior = repo.get_snapshot_by_id(payload.supersedes_snapshot_id)
                if prior is None:
                    raise NotFoundError("supersedes_snapshot_id was not found")
                if (
                    prior.source_object_type != payload.source_object_type
                    or prior.source_object_id != payload.source_object_id
                    or prior.target_currency != target_currency
                    or prior.target_scope != payload.target_scope
                ):
                    raise PolicyViolationError(
                        "Revaluation snapshot must reference a prior snapshot for the same source object, scope, and target currency"
                    )
                existing_successor = repo.get_snapshot_by_supersedes_id(
                    payload.supersedes_snapshot_id
                )
                if existing_successor is not None:
                    raise ConflictError(
                        f"Snapshot {payload.supersedes_snapshot_id} has already been superseded by {existing_successor.id}; "
                        "linear revaluation chains cannot branch"
                    )

            as_of = (
                payload.as_of
                or source_effective_default
                or datetime.now(timezone.utc)
            )
            chosen, direction, applied_rate = self._select_rate_and_direction(
                repo,
                from_currency=orig_currency,
                to_currency=target_currency,
                as_of=as_of,
                rate_source=payload.rate_source,
                rate_type=payload.rate_type,
                allow_inverse=payload.allow_inverse,
                max_age_hours=payload.max_age_hours,
            )
            converted_amount = self._compute_converted_amount(
                original_amount=orig_amount,
                to_currency=target_currency,
                chosen=chosen,
                direction=direction,
            )

            snap = repo.create_snapshot(
                client_id=resolved_client_id,
                source_object_type=payload.source_object_type,
                source_object_id=payload.source_object_id,
                original_amount=Decimal(orig_amount),
                original_currency=orig_currency,
                target_currency=target_currency,
                target_scope=payload.target_scope,
                fx_rate_id=chosen.id,
                applied_rate=applied_rate,
                conversion_direction=direction,
                rate_source=chosen.rate_source,
                rate_type=chosen.rate_type,
                rate_effective_at=chosen.effective_at,
                converted_amount=converted_amount,
                conversion_purpose=payload.conversion_purpose,
                is_revaluation=payload.is_revaluation,
                supersedes_snapshot_id=payload.supersedes_snapshot_id,
                created_by_membership_id=membership_id,
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=membership_id,
                actor_role=ctx.active_role_code or "member",
                action=(
                    "fx.revaluation_recorded"
                    if payload.is_revaluation
                    else "fx.snapshot_recorded"
                ),
                entity_type="fx_translation_snapshot",
                entity_id=snap.id,
                new_state_ref={
                    "source_object_type": snap.source_object_type,
                    "source_object_id": str(snap.source_object_id),
                    "original_currency": snap.original_currency,
                    "original_amount": str(snap.original_amount),
                    "target_currency": snap.target_currency,
                    "converted_amount": str(snap.converted_amount),
                    "fx_rate_id": str(snap.fx_rate_id),
                    "applied_rate": str(snap.applied_rate),
                    "conversion_direction": snap.conversion_direction,
                    "is_revaluation": snap.is_revaluation,
                },
            )
            resp = FxTranslationSnapshotResponse.model_validate(snap)
            if idem_key is not None:
                idem_repo.save_record(
                    operation="fx.create_snapshot",
                    idempotency_key=idem_key,
                    request_hash=req_hash,
                    resource_type="fx_translation_snapshot",
                    resource_id=snap.id,
                    status_code=201,
                    response_payload=resp.model_dump(mode="json"),
                )
            return resp, True

    def list_snapshots(
        self,
        ctx: AuthContext,
        *,
        source_object_type: str | None = None,
        source_object_id: uuid.UUID | None = None,
        client_id: uuid.UUID | None = None,
        target_currency: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[FxTranslationSnapshotResponse], int]:
        firm_id, membership_id = self._require_firm(ctx)
        try:
            norm_target = (
                validate_currency_code(target_currency).code
                if target_currency is not None
                else None
            )
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        with tenant_session(self._session_factory, firm_id) as ts:
            enforce_abac = self._should_enforce_client_abac(ts, ctx, firm_id)
            if client_id is not None:
                self._assert_client_abac(
                    ts, ctx, firm_id, client_id, require_write=False
                )
            rows, total = FxRepository(ts, firm_id).list_snapshots(
                source_object_type=source_object_type,
                source_object_id=source_object_id,
                client_id=client_id,
                target_currency=norm_target,
                enforce_client_grants=enforce_abac,
                actor_membership_id=membership_id,
                offset=offset,
                limit=limit,
            )
            return [
                FxTranslationSnapshotResponse.model_validate(s) for s in rows
            ], total

    def translate_scope_chain(
        self, ctx: AuthContext, payload: FxScopeTranslationRequest
    ) -> FxScopeTranslationResponse:
        """Translate transaction -> client functional -> firm reporting without double conversion or silent fallbacks."""
        firm_id, _ = self._require_firm(ctx)
        try:
            tx_currency = validate_currency_code(payload.transaction_currency).code
            orig_amount = validate_monetary_precision(
                payload.amount, tx_currency, field_name="amount"
            )
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        as_of = payload.as_of or datetime.now(timezone.utc)

        with tenant_session(self._session_factory, firm_id) as ts:
            firm = ts.execute(
                select(Firm).where(Firm.id == firm_id)
            ).scalar_one_or_none()
            client = ts.execute(
                select(Client).where(
                    Client.firm_id == firm_id, Client.id == payload.client_id
                )
            ).scalar_one_or_none()
            if firm is None or client is None:
                raise NotFoundError("Firm or client was not found")

            self._assert_client_abac(ts, ctx, firm_id, client.id)

            client_cur = client.functional_currency
            firm_cur = firm.base_currency
            repo = FxRepository(ts, firm_id)
            legs: list[FxScopeChainLeg] = []

            # Leg 1: transaction_currency -> client_functional_currency
            if tx_currency == client_cur:
                func_amount = quantize_for_currency(orig_amount, client_cur)
                legs.append(
                    FxScopeChainLeg(
                        from_currency=tx_currency,
                        to_currency=client_cur,
                        scope="client_functional",
                        input_amount=orig_amount,
                        output_amount=func_amount,
                        status="identity",
                        conversion_direction="identity",
                        applied_rate=Decimal("1.000000000000"),
                    )
                )
            else:
                try:
                    chosen, direction, applied_rate = self._select_rate_and_direction(
                        repo,
                        from_currency=tx_currency,
                        to_currency=client_cur,
                        as_of=as_of,
                        rate_source=payload.rate_source,
                        rate_type=payload.rate_type,
                        allow_inverse=payload.allow_inverse,
                        max_age_hours=payload.max_age_hours,
                    )
                    func_amount = self._compute_converted_amount(
                        original_amount=orig_amount,
                        to_currency=client_cur,
                        chosen=chosen,
                        direction=direction,
                    )
                    legs.append(
                        FxScopeChainLeg(
                            from_currency=tx_currency,
                            to_currency=client_cur,
                            scope="client_functional",
                            input_amount=orig_amount,
                            output_amount=func_amount,
                            status="translated",
                            conversion_direction=direction,  # type: ignore[arg-type]
                            fx_rate_id=chosen.id,
                            applied_rate=applied_rate,
                            rate_source=chosen.rate_source,
                            rate_type=chosen.rate_type,
                            rate_effective_at=chosen.effective_at,
                        )
                    )
                except (NotFoundError, ConflictError, _FxStaleRateError) as exc:
                    legs.append(
                        FxScopeChainLeg(
                            from_currency=tx_currency,
                            to_currency=client_cur,
                            scope="client_functional",
                            input_amount=orig_amount,
                            output_amount=None,
                            status="untranslated",
                            reason=str(exc),
                        )
                    )
                    return FxScopeTranslationResponse(
                        client_id=client.id,
                        transaction_currency=tx_currency,
                        client_functional_currency=client_cur,
                        firm_reporting_currency=firm_cur,
                        original_amount=orig_amount,
                        client_functional_amount=None,
                        firm_reporting_amount=None,
                        status="untranslated",
                        untranslated_reason=str(exc),
                        legs=legs,
                    )

            if not payload.include_firm_reporting:
                return FxScopeTranslationResponse(
                    client_id=client.id,
                    transaction_currency=tx_currency,
                    client_functional_currency=client_cur,
                    firm_reporting_currency=firm_cur,
                    original_amount=orig_amount,
                    client_functional_amount=func_amount,
                    firm_reporting_amount=(
                        func_amount if client_cur == firm_cur else None
                    ),
                    status="translated",
                    legs=legs,
                )

            # Leg 2: client_functional_currency -> firm_reporting_currency (if distinct)
            if client_cur == firm_cur:
                legs.append(
                    FxScopeChainLeg(
                        from_currency=client_cur,
                        to_currency=firm_cur,
                        scope="firm_reporting",
                        input_amount=func_amount,
                        output_amount=func_amount,
                        status="identity",
                        conversion_direction="identity",
                        applied_rate=Decimal("1.000000000000"),
                    )
                )
                return FxScopeTranslationResponse(
                    client_id=client.id,
                    transaction_currency=tx_currency,
                    client_functional_currency=client_cur,
                    firm_reporting_currency=firm_cur,
                    original_amount=orig_amount,
                    client_functional_amount=func_amount,
                    firm_reporting_amount=func_amount,
                    status="translated",
                    legs=legs,
                )

            try:
                chosen2, direction2, applied_rate2 = self._select_rate_and_direction(
                    repo,
                    from_currency=client_cur,
                    to_currency=firm_cur,
                    as_of=as_of,
                    rate_source=payload.rate_source,
                    rate_type=payload.rate_type,
                    allow_inverse=payload.allow_inverse,
                    max_age_hours=payload.max_age_hours,
                )
                firm_amount = self._compute_converted_amount(
                    original_amount=func_amount,
                    to_currency=firm_cur,
                    chosen=chosen2,
                    direction=direction2,
                )
                legs.append(
                    FxScopeChainLeg(
                        from_currency=client_cur,
                        to_currency=firm_cur,
                        scope="firm_reporting",
                        input_amount=func_amount,
                        output_amount=firm_amount,
                        status="translated",
                        conversion_direction=direction2,  # type: ignore[arg-type]
                        fx_rate_id=chosen2.id,
                        applied_rate=applied_rate2,
                        rate_source=chosen2.rate_source,
                        rate_type=chosen2.rate_type,
                        rate_effective_at=chosen2.effective_at,
                    )
                )
                return FxScopeTranslationResponse(
                    client_id=client.id,
                    transaction_currency=tx_currency,
                    client_functional_currency=client_cur,
                    firm_reporting_currency=firm_cur,
                    original_amount=orig_amount,
                    client_functional_amount=func_amount,
                    firm_reporting_amount=firm_amount,
                    status="translated",
                    legs=legs,
                )
            except (NotFoundError, ConflictError, _FxStaleRateError) as exc:
                legs.append(
                    FxScopeChainLeg(
                        from_currency=client_cur,
                        to_currency=firm_cur,
                        scope="firm_reporting",
                        input_amount=func_amount,
                        output_amount=None,
                        status="untranslated",
                        reason=str(exc),
                    )
                )
                return FxScopeTranslationResponse(
                    client_id=client.id,
                    transaction_currency=tx_currency,
                    client_functional_currency=client_cur,
                    firm_reporting_currency=firm_cur,
                    original_amount=orig_amount,
                    client_functional_amount=func_amount,
                    firm_reporting_amount=None,
                    status="untranslated",
                    untranslated_reason=str(exc),
                    legs=legs,
                )
