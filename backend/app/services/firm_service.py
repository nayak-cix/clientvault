"""Tenant-scoped firm currency governance service."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.currencies import get_currency_info, validate_currency_code
from app.core.exceptions import (
    NotFoundError,
    PolicyViolationError,
    TenantContextError,
    ValidationError,
)
from app.db.models.accounting import Client, JournalEntry, LedgerEntry, Transaction
from app.db.models.fx import FxTranslationSnapshot
from app.db.models.tenant import Firm
from app.db.session import tenant_session
from app.repositories.idempotency import (
    IdempotencyRepository,
    canonical_request_hash,
    validate_idempotency_key,
)
from app.schemas.firm import (
    FirmBaseCurrencyUpdateRequest,
    FirmBaseCurrencyUpdateResponse,
    FirmCurrencySettingsResponse,
)
from app.security.audit import AuditService
from app.services.auth_service import AuthContext


class FirmGovernanceService:
    """Manages explicit, audited firm base/reporting currency governance without altering historical records."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _require_firm(ctx: AuthContext) -> tuple[uuid.UUID, uuid.UUID]:
        if ctx.active_firm_id is None or ctx.active_membership_id is None:
            raise TenantContextError("Active firm context and membership are required")
        return ctx.active_firm_id, ctx.active_membership_id

    @staticmethod
    def _collect_counts(
        session: Session, firm_id: uuid.UUID
    ) -> tuple[int, int, int, int]:
        client_count = int(
            session.execute(
                select(func.count(Client.id)).where(Client.firm_id == firm_id)
            ).scalar_one()
        )
        posted_tx_count = int(
            session.execute(
                select(func.count(Transaction.id)).where(
                    Transaction.firm_id == firm_id,
                    Transaction.status.in_(("imported", "posted", "reconciled", "reversed")),
                )
            ).scalar_one()
        )
        ledger_count = int(
            session.execute(
                select(func.count(LedgerEntry.id)).where(
                    LedgerEntry.firm_id == firm_id
                )
            ).scalar_one()
        ) + int(
            session.execute(
                select(func.count(JournalEntry.id)).where(
                    JournalEntry.firm_id == firm_id
                )
            ).scalar_one()
        )
        snapshot_count = int(
            session.execute(
                select(func.count(FxTranslationSnapshot.id)).where(
                    FxTranslationSnapshot.firm_id == firm_id
                )
            ).scalar_one()
        )
        return client_count, posted_tx_count, ledger_count, snapshot_count

    @staticmethod
    def _to_settings_response(
        firm: Firm,
        *,
        client_count: int,
        posted_tx_count: int,
        ledger_count: int,
        snapshot_count: int,
    ) -> FirmCurrencySettingsResponse:
        info = get_currency_info(firm.base_currency)
        return FirmCurrencySettingsResponse(
            firm_id=firm.id,
            firm_code=firm.firm_code,
            firm_name=firm.legal_name,
            base_currency=firm.base_currency,
            currency_minor_units=info.minor_units if info else 2,
            currency_display_name=info.display_name if info else firm.base_currency,
            status=firm.status,
            has_existing_clients=client_count > 0,
            has_posted_transactions=posted_tx_count > 0,
            has_ledger_entries=ledger_count > 0,
            has_fx_translation_snapshots=snapshot_count > 0,
            updated_at=firm.updated_at,
        )

    def get_settings(self, ctx: AuthContext) -> FirmCurrencySettingsResponse:
        firm_id, _ = self._require_firm(ctx)
        with tenant_session(self._session_factory, firm_id) as ts:
            firm = ts.execute(
                select(Firm).where(Firm.id == firm_id)
            ).scalar_one_or_none()
            if firm is None:
                raise NotFoundError("Active firm record was not found")
            client_count, posted_tx_count, ledger_count, snapshot_count = (
                self._collect_counts(ts, firm_id)
            )
            return self._to_settings_response(
                firm,
                client_count=client_count,
                posted_tx_count=posted_tx_count,
                ledger_count=ledger_count,
                snapshot_count=snapshot_count,
            )

    def update_base_currency(
        self,
        ctx: AuthContext,
        payload: FirmBaseCurrencyUpdateRequest,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[FirmBaseCurrencyUpdateResponse, bool]:
        firm_id, membership_id = self._require_firm(ctx)
        try:
            new_currency = validate_currency_code(payload.base_currency).code
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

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
                    operation="firm.update_base_currency",
                    idempotency_key=idem_key,
                    request_hash=req_hash,
                )
                if replay is not None:
                    return (
                        FirmBaseCurrencyUpdateResponse.model_validate(
                            replay.response_payload
                        ),
                        False,
                    )

            firm = ts.execute(
                select(Firm).where(Firm.id == firm_id).with_for_update()
            ).scalar_one_or_none()
            if firm is None:
                raise NotFoundError("Active firm record was not found")

            prev_currency = firm.base_currency
            if prev_currency == new_currency:
                raise ValidationError(
                    f"Firm base_currency is already '{new_currency}'"
                )

            client_count, posted_tx_count, ledger_count, snapshot_count = (
                self._collect_counts(ts, firm_id)
            )
            has_financial_history = (
                posted_tx_count > 0 or ledger_count > 0 or snapshot_count > 0
            )
            if has_financial_history and not payload.confirm_existing_financial_records:
                raise PolicyViolationError(
                    "Firm has existing posted financial activity or historical translation snapshots. "
                    "Set confirm_existing_financial_records=true to proceed; historical transactions, "
                    "ledger entries, and prior reporting snapshots will be preserved unaltered."
                )

            firm.base_currency = new_currency
            ts.flush()

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=membership_id,
                actor_role=ctx.active_role_code or "member",
                action="firm.base_currency_updated",
                entity_type="firm",
                entity_id=firm.id,
                previous_state_ref={"base_currency": prev_currency},
                new_state_ref={
                    "base_currency": new_currency,
                    "change_reason": payload.change_reason,
                    "confirm_existing_financial_records": payload.confirm_existing_financial_records,
                    "posted_transactions_preserved": posted_tx_count,
                    "ledger_entries_preserved": ledger_count,
                    "fx_snapshots_preserved": snapshot_count,
                },
            )
            policy_note = (
                "Existing posted transactions, ledger entries, client functional currencies, "
                "and historical FX translation snapshots remain immutable in their original currencies."
            )
            resp = FirmBaseCurrencyUpdateResponse(
                settings=self._to_settings_response(
                    firm,
                    client_count=client_count,
                    posted_tx_count=posted_tx_count,
                    ledger_count=ledger_count,
                    snapshot_count=snapshot_count,
                ),
                previous_base_currency=prev_currency,
                new_base_currency=new_currency,
                historical_records_preserved=True,
                policy_note=policy_note,
            )
            if idem_key is not None:
                idem_repo.save_record(
                    operation="firm.update_base_currency",
                    idempotency_key=idem_key,
                    request_hash=req_hash,
                    resource_type="firm",
                    resource_id=firm.id,
                    status_code=200,
                    response_payload=resp.model_dump(mode="json"),
                )
            return resp, True
