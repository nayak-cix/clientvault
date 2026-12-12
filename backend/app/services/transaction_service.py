"""Financial Accounts & Transactions application service (Domain C)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.db.models.accounting import LedgerEntry
from app.db.session import tenant_session
from app.repositories.clients import ClientRepository
from app.repositories.idempotency import canonical_request_hash
from app.repositories.periods import PeriodRepository
from app.repositories.transactions import AccountingAccountRepository, TransactionRepository
from app.schemas.transactions import (
    ChartOfAccountCreateRequest,
    ChartOfAccountResponse,
    FinancialAccountCreateRequest,
    FinancialAccountResponse,
    TransactionCreateRequest,
    TransactionPostRequest,
    TransactionResponse,
    TransactionUpdateRequest,
)
from app.security.audit import AuditService
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService


class TransactionService:
    """Orchestrates account setup, idempotent transaction ingestion, draft edits, and posting."""

    def __init__(self, *, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def create_chart_of_account(
        self, ctx: AuthContext, payload: ChartOfAccountCreateRequest
    ) -> ChartOfAccountResponse:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:run")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        try:
            with tenant_session(self._session_factory, firm_id) as ts:
                client = ClientRepository(ts, firm_id).get_by_id(payload.client_id)
                if client is None or client.status == "archived":
                    raise NotFoundError("Active client was not found")

                acct_repo = AccountingAccountRepository(ts, firm_id)
                if payload.parent_account_id is not None:
                    parent = acct_repo.get_coa_by_id(payload.parent_account_id)
                    if parent is None or parent.client_id != payload.client_id:
                        raise ValidationError(
                            "parent_account_id must belong to the same client"
                        )

                coa = acct_repo.create_coa(
                    client_id=payload.client_id,
                    account_code=payload.account_code,
                    account_name=payload.account_name,
                    account_type=payload.account_type,
                    normal_balance=payload.normal_balance,
                    currency=payload.currency,
                    parent_account_id=payload.parent_account_id,
                )
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="coa.created",
                    entity_type="chart_of_account",
                    entity_id=coa.id,
                    new_state_ref={"account_code": coa.account_code, "currency": coa.currency},
                )
                return ChartOfAccountResponse.model_validate(coa)
        except IntegrityError as exc:
            raise ConflictError("Chart of accounts code already exists for this client") from exc

    def create_financial_account(
        self, ctx: AuthContext, payload: FinancialAccountCreateRequest
    ) -> FinancialAccountResponse:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:run")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            client = ClientRepository(ts, firm_id).get_by_id(payload.client_id)
            if client is None or client.status == "archived":
                raise NotFoundError("Active client was not found")

            acct_repo = AccountingAccountRepository(ts, firm_id)
            gl = acct_repo.get_coa_by_id(payload.gl_account_id)
            if gl is None or gl.client_id != payload.client_id:
                raise ValidationError("gl_account_id must belong to the same client")

            fa = acct_repo.create_financial_account(
                client_id=payload.client_id,
                gl_account_id=payload.gl_account_id,
                account_name=payload.account_name,
                account_kind=payload.account_kind,
                institution_name=payload.institution_name,
                account_mask=payload.account_mask,
                currency=payload.currency,
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="financial_account.created",
                entity_type="financial_account",
                entity_id=fa.id,
                new_state_ref={"account_kind": fa.account_kind, "currency": fa.currency},
            )
            return FinancialAccountResponse.model_validate(fa)

    @staticmethod
    def _compute_tx_payload_hash(payload: TransactionCreateRequest) -> str:
        return canonical_request_hash(
            {
                "client_id": str(payload.client_id),
                "period_id": str(payload.period_id),
                "financial_account_id": str(payload.financial_account_id),
                "source_system": payload.source_system,
                "external_transaction_ref": payload.external_transaction_ref.strip(),
                "transaction_date": payload.transaction_date.isoformat(),
                "direction": payload.direction,
                "amount": f"{payload.amount:.4f}",
                "currency": payload.currency,
            }
        )

    def create_transaction(
        self, ctx: AuthContext, payload: TransactionCreateRequest
    ) -> tuple[TransactionResponse, bool]:
        AuthorizationService.authorize_any(
            ctx, required_permissions=("documents:upload", "reconciliation:run")
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        computed_hash = payload.raw_payload_hash or self._compute_tx_payload_hash(payload)

        try:
            with tenant_session(self._session_factory, firm_id) as ts:
                tx_repo = TransactionRepository(ts, firm_id)

                # Idempotency check (deterministic replay vs conflicting payload)
                existing_idem = tx_repo.get_by_idempotency_key(payload.idempotency_key.strip())
                if existing_idem is not None:
                    if (
                        existing_idem.raw_payload_hash == computed_hash
                        and existing_idem.client_id == payload.client_id
                        and existing_idem.period_id == payload.period_id
                        and existing_idem.financial_account_id == payload.financial_account_id
                        and existing_idem.amount == payload.amount
                        and existing_idem.currency == payload.currency
                        and existing_idem.direction == payload.direction
                    ):
                        return TransactionResponse.model_validate(existing_idem), False
                    raise ConflictError(
                        "Idempotency key already used for a different transaction payload"
                    )

                existing_ext = tx_repo.get_by_external_ref(
                    financial_account_id=payload.financial_account_id,
                    external_transaction_ref=payload.external_transaction_ref.strip(),
                )
                if existing_ext is not None:
                    raise ConflictError(
                        "Duplicate external_transaction_ref for this financial account"
                    )

                client = ClientRepository(ts, firm_id).get_by_id(payload.client_id)
                if client is None or client.status in ("archived", "inactive"):
                    raise ConflictError("Client is missing, inactive, or archived")

                period = PeriodRepository(ts, firm_id).get_by_id(payload.period_id)
                if period is None or period.client_id != payload.client_id:
                    raise ValidationError(
                        "period_id must exist and belong to the specified client"
                    )
                if period.close_status == "closed":
                    raise ConflictError("Cannot register transactions into a closed period")
                if (
                    payload.transaction_date < period.start_date
                    or payload.transaction_date > period.end_date
                ):
                    raise ValidationError(
                        "transaction_date must fall within the accounting period date range"
                    )

                fa = AccountingAccountRepository(ts, firm_id).get_financial_account_by_id(
                    payload.financial_account_id
                )
                if fa is None or fa.client_id != payload.client_id:
                    raise ValidationError(
                        "financial_account_id must exist and belong to the specified client"
                    )
                if fa.status != "active":
                    raise ConflictError("Financial account is not active")
                if fa.currency != payload.currency:
                    raise ValidationError(
                        "Transaction currency must match the financial account currency"
                    )

                tx = tx_repo.create(
                    client_id=payload.client_id,
                    period_id=payload.period_id,
                    financial_account_id=payload.financial_account_id,
                    source_system=payload.source_system,
                    external_transaction_ref=payload.external_transaction_ref,
                    idempotency_key=payload.idempotency_key,
                    transaction_date=payload.transaction_date,
                    direction=payload.direction,
                    amount=payload.amount,
                    currency=payload.currency,
                    description=payload.description,
                    counterparty_name=payload.counterparty_name,
                    raw_payload_hash=computed_hash,
                )
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="transaction.registered",
                    entity_type="transaction",
                    entity_id=tx.id,
                    new_state_ref={
                        "client_id": str(tx.client_id),
                        "period_id": str(tx.period_id),
                        "amount": str(tx.amount),
                        "currency": tx.currency,
                        "direction": tx.direction,
                        "status": tx.status,
                    },
                )
                return TransactionResponse.model_validate(tx), True
        except IntegrityError as exc:
            raise ConflictError("Duplicate transaction registration detected") from exc

    def get_transaction(
        self, ctx: AuthContext, *, transaction_id: uuid.UUID
    ) -> TransactionResponse:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            tx = TransactionRepository(ts, firm_id).get_by_id(transaction_id)
            if tx is None:
                raise NotFoundError("Transaction was not found")
            return TransactionResponse.model_validate(tx)

    def list_transactions(
        self,
        ctx: AuthContext,
        *,
        offset: int,
        limit: int,
        client_id: uuid.UUID | None = None,
        period_id: uuid.UUID | None = None,
        financial_account_id: uuid.UUID | None = None,
        status: str | None = None,
        direction: str | None = None,
        sort_by: str = "transaction_date",
        sort_order: str = "desc",
    ) -> tuple[list[TransactionResponse], int]:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            items, total = TransactionRepository(ts, firm_id).list_paginated(
                offset=offset,
                limit=limit,
                client_id=client_id,
                period_id=period_id,
                financial_account_id=financial_account_id,
                status=status,
                direction=direction,
                sort_by=sort_by,
                sort_order=sort_order,
            )
            return [TransactionResponse.model_validate(t) for t in items], total

    def update_draft_transaction(
        self,
        ctx: AuthContext,
        *,
        transaction_id: uuid.UUID,
        payload: TransactionUpdateRequest,
    ) -> TransactionResponse:
        AuthorizationService.authorize_any(
            ctx, required_permissions=("documents:upload", "reconciliation:run")
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            tx_repo = TransactionRepository(ts, firm_id)
            tx = tx_repo.get_by_id(transaction_id, for_update=True)
            if tx is None:
                raise NotFoundError("Transaction was not found")
            if tx.status != "imported":
                raise ConflictError(
                    f"Transaction in status '{tx.status}' is immutable and cannot be modified"
                )

            period = PeriodRepository(ts, firm_id).get_by_id(tx.period_id)
            if period is None or period.close_status == "closed":
                raise ConflictError("Transactions in closed periods cannot be modified")

            if payload.transaction_date is not None:
                if (
                    payload.transaction_date < period.start_date
                    or payload.transaction_date > period.end_date
                ):
                    raise ValidationError(
                        "transaction_date must fall within the accounting period date range"
                    )
                tx.transaction_date = payload.transaction_date
            if payload.direction is not None:
                tx.direction = payload.direction
            if payload.amount is not None:
                tx.amount = payload.amount
            if payload.currency is not None:
                fa = AccountingAccountRepository(ts, firm_id).get_financial_account_by_id(
                    tx.financial_account_id
                )
                if fa is not None and fa.currency != payload.currency:
                    raise ValidationError(
                        "Transaction currency must match financial account currency"
                    )
                tx.currency = payload.currency
            if payload.description is not None:
                tx.description = payload.description.strip()
            if payload.counterparty_name is not None:
                tx.counterparty_name = payload.counterparty_name.strip()

            ts.flush()
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="transaction.draft_updated",
                entity_type="transaction",
                entity_id=tx.id,
                new_state_ref={
                    "amount": str(tx.amount),
                    "direction": tx.direction,
                    "currency": tx.currency,
                },
            )
            return TransactionResponse.model_validate(tx)

    def post_transaction(
        self,
        ctx: AuthContext,
        *,
        transaction_id: uuid.UUID,
        payload: TransactionPostRequest,
    ) -> TransactionResponse:
        AuthorizationService.authorize(ctx, required_permission="adjustments:approve")
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            tx_repo = TransactionRepository(ts, firm_id)
            tx = tx_repo.get_by_id(transaction_id, for_update=True)
            if tx is None:
                raise NotFoundError("Transaction was not found")
            if tx.status != "imported":
                raise ConflictError(
                    f"Only draft ('imported') transactions can be posted (current: '{tx.status}')"
                )

            period = PeriodRepository(ts, firm_id).get_by_id(tx.period_id)
            if period is None or period.close_status == "closed":
                raise ConflictError("Cannot post transactions into a closed period")

            now = datetime.now(timezone.utc)
            tx.status = "posted"
            tx.posted_at = now

            ledger_entry_id: uuid.UUID | None = None
            if payload.gl_account_id is not None:
                gl = AccountingAccountRepository(ts, firm_id).get_coa_by_id(
                    payload.gl_account_id
                )
                if gl is None or gl.client_id != tx.client_id:
                    raise ValidationError("gl_account_id must belong to the transaction's client")
                if gl.currency != tx.currency:
                    raise ValidationError("GL account currency must match transaction currency")
                debit_amt = tx.amount if tx.direction == "debit" else Decimal("0.0000")
                credit_amt = tx.amount if tx.direction == "credit" else Decimal("0.0000")
                entry = LedgerEntry(
                    firm_id=firm_id,
                    client_id=tx.client_id,
                    period_id=tx.period_id,
                    gl_account_id=gl.id,
                    transaction_id=tx.id,
                    journal_batch_ref=payload.journal_batch_ref or f"POST-{tx.id.hex[:12]}",
                    entry_date=tx.transaction_date,
                    debit_amount=debit_amt,
                    credit_amount=credit_amt,
                    currency=tx.currency,
                    status="posted",
                    approved_by_membership_id=ctx.active_membership_id,
                )
                ts.add(entry)
                ts.flush()
                ledger_entry_id = entry.id

            ts.flush()
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "partner_approver",
                action="transaction.posted",
                entity_type="transaction",
                entity_id=tx.id,
                previous_state_ref={"status": "imported"},
                new_state_ref={
                    "status": "posted",
                    "amount": str(tx.amount),
                    "ledger_entry_id": str(ledger_entry_id) if ledger_entry_id else None,
                },
            )
            return TransactionResponse.model_validate(tx)
