"""Client Management application service (Domain A)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.currencies import validate_currency_code
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.db.models.accounting import Client
from app.db.session import tenant_session
from app.repositories.clients import ClientRepository
from app.repositories.idempotency import (
    IdempotencyRepository,
    canonical_request_hash,
    validate_idempotency_key,
)
from app.schemas.clients import (
    ClientCreateRequest,
    ClientOperationalStatusResponse,
    ClientResponse,
    ClientUpdateRequest,
)
from app.security.audit import AuditService
from app.services._fx_governance import assert_client_abac, should_enforce_client_abac
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService


class ClientService:
    """Orchestrates firm-scoped client lifecycle and operational status."""

    def __init__(self, *, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def create_client(
        self,
        ctx: AuthContext,
        payload: ClientCreateRequest,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[ClientResponse, bool]:
        AuthorizationService.authorize_any(
            ctx, required_permissions=("users:manage", "close:signoff")
        )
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
                        operation="clients.create",
                        idempotency_key=idem_key,
                        request_hash=req_hash,
                    )
                    if replay is not None:
                        return ClientResponse.model_validate(replay.response_payload), False

                repo = ClientRepository(ts, firm_id)
                client = repo.create(
                    client_code=payload.client_code,
                    legal_name=payload.legal_name,
                    sector=payload.sector,
                    registration_ref=payload.registration_ref,
                    functional_currency=payload.functional_currency,
                    status=payload.status,
                )
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="client.created",
                    entity_type="client",
                    entity_id=client.id,
                    new_state_ref={
                        "client_code": client.client_code,
                        "status": client.status,
                        "functional_currency": client.functional_currency,
                    },
                )
                resp = ClientResponse.model_validate(client)
                if idem_key is not None:
                    idem_repo.save_record(
                        operation="clients.create",
                        idempotency_key=idem_key,
                        request_hash=req_hash,
                        resource_type="client",
                        resource_id=client.id,
                        status_code=201,
                        response_payload=resp.model_dump(mode="json"),
                    )
                return resp, True
        except IntegrityError as exc:
            raise ConflictError("Client with this client_code already exists in firm") from exc

    def get_client(self, ctx: AuthContext, *, client_id: uuid.UUID) -> ClientResponse:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            client = ClientRepository(ts, firm_id).get_by_id(client_id)
            if client is None:
                raise NotFoundError("Client was not found")
            assert_client_abac(ts, ctx, firm_id, client.id, require_write=False)
            return ClientResponse.model_validate(client)

    def list_clients(
        self,
        ctx: AuthContext,
        *,
        offset: int,
        limit: int,
        status: str | None = None,
        search: str | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
    ) -> tuple[list[ClientResponse], int]:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            enforce_abac = should_enforce_client_abac(ts, ctx, firm_id)
            items, total = ClientRepository(ts, firm_id).list_paginated(
                offset=offset,
                limit=limit,
                status=status,
                search=search,
                sort_by=sort_by,
                sort_order=sort_order,
                enforce_client_grants=enforce_abac,
                actor_membership_id=ctx.active_membership_id,
            )
            return [ClientResponse.model_validate(c) for c in items], total

    def update_client(
        self,
        ctx: AuthContext,
        *,
        client_id: uuid.UUID,
        payload: ClientUpdateRequest,
    ) -> ClientResponse:
        AuthorizationService.authorize_any(
            ctx, required_permissions=("users:manage", "close:signoff")
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = ClientRepository(ts, firm_id)
            client = repo.get_by_id(client_id, for_update=True)
            if client is None:
                raise NotFoundError("Client was not found")
            assert_client_abac(ts, ctx, firm_id, client.id, require_write=True)
            if client.status == "archived":
                raise ConflictError("Archived clients cannot be modified")

            prev: dict[str, Any] = {
                "legal_name": client.legal_name,
                "status": client.status,
                "functional_currency": client.functional_currency,
            }
            currency_governance_audit: dict[str, Any] = {}
            if payload.legal_name is not None:
                client.legal_name = payload.legal_name.strip()
            if payload.sector is not None:
                client.sector = payload.sector.strip()
            if payload.registration_ref is not None:
                client.registration_ref = payload.registration_ref.strip()
            if payload.functional_currency is not None:
                try:
                    new_currency = validate_currency_code(
                        payload.functional_currency
                    ).code
                except ValueError as exc:
                    raise ValidationError(str(exc)) from exc
                if new_currency != client.functional_currency:
                    gov = repo.get_currency_governance_snapshot(client.id)
                    if (
                        int(gov["posted_transactions_count"]) > 0
                        or int(gov["ledger_entries_count"]) > 0
                        or int(gov.get("journal_entries_count", 0)) > 0
                        or int(gov.get("fx_revaluation_runs_count", 0)) > 0
                        or int(gov.get("settlement_allocations_count", 0)) > 0
                        or int(gov.get("presentation_translation_runs_count", 0)) > 0
                        or int(gov["fx_snapshots_count"]) > 0
                    ):
                        raise ConflictError(
                            "Cannot change client functional_currency after posted transactions, "
                            "ledger entries, journal entries, FX revaluations, settlements, translations, "
                            "or FX translation snapshots exist. Historical financial records remain immutable "
                            "in their original currencies."
                        )
                    if int(gov["draft_transactions_count"]) > 0:
                        raise ConflictError(
                            "Cannot change client functional_currency while draft/imported transactions exist. "
                            "Void or resolve draft transactions before changing functional_currency."
                        )
                    client.functional_currency = new_currency
                    currency_governance_audit = {
                        "functional_currency_changed": True,
                        "preserved_coa_currencies": gov["coa_currencies"],
                        "preserved_financial_account_currencies": gov[
                            "financial_account_currencies"
                        ],
                    }
            if payload.status is not None:
                client.status = payload.status
            ts.flush()

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="client.updated",
                entity_type="client",
                entity_id=client.id,
                previous_state_ref=prev,
                new_state_ref={
                    "legal_name": client.legal_name,
                    "status": client.status,
                    "functional_currency": client.functional_currency,
                    **currency_governance_audit,
                },
            )
            return ClientResponse.model_validate(client)

    def archive_client(self, ctx: AuthContext, *, client_id: uuid.UUID) -> ClientResponse:
        AuthorizationService.authorize_any(
            ctx, required_permissions=("users:manage", "retention:manage")
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = ClientRepository(ts, firm_id)
            client = repo.get_by_id(client_id, for_update=True)
            if client is None:
                raise NotFoundError("Client was not found")
            assert_client_abac(ts, ctx, firm_id, client.id, require_write=True)
            if client.status == "archived":
                return ClientResponse.model_validate(client)

            prev_status = client.status
            client.status = "archived"
            ts.flush()

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="client.archived",
                entity_type="client",
                entity_id=client.id,
                previous_state_ref={"status": prev_status},
                new_state_ref={"status": "archived"},
            )
            return ClientResponse.model_validate(client)

    def get_operational_status(
        self, ctx: AuthContext, *, client_id: uuid.UUID
    ) -> ClientOperationalStatusResponse:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = ClientRepository(ts, firm_id)
            client = repo.get_by_id(client_id)
            if client is None:
                raise NotFoundError("Client was not found")
            assert_client_abac(ts, ctx, firm_id, client.id, require_write=False)
            counts = repo.get_operational_counts(client.id)
            return ClientOperationalStatusResponse(
                client_id=client.id,
                client_code=client.client_code,
                legal_name=client.legal_name,
                status=client.status,  # type: ignore[arg-type]
                functional_currency=client.functional_currency,
                active_periods_count=int(counts["active_periods_count"] or 0),
                closed_periods_count=int(counts["closed_periods_count"] or 0),
                open_exceptions_count=int(counts["open_exceptions_count"] or 0),
                transactions_count=int(counts["transactions_count"] or 0),
                last_reconciled_at=counts["last_reconciled_at"],  # type: ignore[arg-type]
            )
