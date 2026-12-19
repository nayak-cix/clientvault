"""Financial Documents & Evidence application service (Domain D)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import AppSettings
from app.core.exceptions import ConflictError, NotFoundError, PolicyViolationError, ValidationError
from app.db.models.ai import ExtractionRun
from app.db.session import tenant_session
from app.repositories.clients import ClientRepository
from app.repositories.documents import DocumentRepository
from app.repositories.exceptions import ExceptionRepository
from app.repositories.idempotency import (
    IdempotencyRepository,
    canonical_request_hash,
    validate_idempotency_key,
)
from app.repositories.periods import PeriodRepository
from app.repositories.rag import RagDocumentRepository
from app.repositories.reconciliations import ReconciliationRepository
from app.repositories.transactions import TransactionRepository
from app.schemas.documents import (
    DocumentRegisterRequest,
    DocumentResponse,
    EvidenceLinkCreateRequest,
    EvidenceLinkResponse,
)
from app.security.audit import AuditService
from app.services._fx_governance import assert_client_abac, should_enforce_client_abac
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService


class DocumentService:
    """Orchestrates opaque document metadata registration and tenant-safe evidence linking."""

    def __init__(
        self, *, session_factory: sessionmaker[Session], settings: AppSettings
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings

    def register_document(
        self,
        ctx: AuthContext,
        payload: DocumentRegisterRequest,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[DocumentResponse, bool]:
        AuthorizationService.authorize(ctx, required_permission="documents:upload")
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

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
                    operation="documents.register",
                    idempotency_key=idem_key,
                    request_hash=req_hash,
                )
                if replay is not None:
                    return DocumentResponse.model_validate(replay.response_payload), False

            client = ClientRepository(ts, firm_id).get_by_id(payload.client_id)
            if client is None or client.status == "archived":
                raise ConflictError("Client is missing or archived")
            assert_client_abac(ts, ctx, firm_id, client.id, require_write=True)

            if payload.period_id is not None:
                period = PeriodRepository(ts, firm_id).get_by_id(payload.period_id)
                if period is None or period.client_id != payload.client_id:
                    raise ValidationError(
                        "period_id must exist and belong to the specified client"
                    )

            # Generate opaque server-controlled storage key (no client path control)
            opaque_storage_key = f"firms/{firm_id}/clients/{payload.client_id}/{uuid.uuid4()}"

            doc = DocumentRepository(ts, firm_id).register(
                client_id=payload.client_id,
                period_id=payload.period_id,
                storage_backend=payload.storage_backend,
                storage_key=opaque_storage_key,
                original_filename=payload.original_filename,
                mime_type=payload.mime_type,
                byte_size=payload.byte_size,
                sha256_digest=payload.sha256_digest,
                encryption_key_id=self._settings.encryption_key_id,
                uploaded_by_membership_id=ctx.active_membership_id,
                processing_status=payload.processing_status,
                legal_hold=payload.legal_hold,
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="document.registered",
                entity_type="document",
                entity_id=doc.id,
                new_state_ref={
                    "client_id": str(doc.client_id),
                    "mime_type": doc.mime_type,
                    "byte_size": doc.byte_size,
                    "sha256_digest": doc.sha256_digest,
                    "processing_status": doc.processing_status,
                },
            )
            resp = DocumentResponse.model_validate(doc)
            if idem_key is not None:
                idem_repo.save_record(
                    operation="documents.register",
                    idempotency_key=idem_key,
                    request_hash=req_hash,
                    resource_type="document",
                    resource_id=doc.id,
                    status_code=201,
                    response_payload=resp.model_dump(mode="json"),
                )
            return resp, True

    def get_document(
        self, ctx: AuthContext, *, document_id: uuid.UUID
    ) -> DocumentResponse:
        AuthorizationService.authorize(ctx, required_permission="documents:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            doc = DocumentRepository(ts, firm_id).get_by_id(document_id)
            if doc is None:
                raise NotFoundError("Document was not found")
            assert_client_abac(ts, ctx, firm_id, doc.client_id, require_write=False)
            return DocumentResponse.model_validate(doc)

    def list_documents(
        self,
        ctx: AuthContext,
        *,
        offset: int,
        limit: int,
        client_id: uuid.UUID | None = None,
        period_id: uuid.UUID | None = None,
        processing_status: str | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
    ) -> tuple[list[DocumentResponse], int]:
        AuthorizationService.authorize(ctx, required_permission="documents:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            enforce_abac = should_enforce_client_abac(ts, ctx, firm_id)
            if client_id is not None:
                assert_client_abac(ts, ctx, firm_id, client_id, require_write=False)
            items, total = DocumentRepository(ts, firm_id).list_paginated(
                offset=offset,
                limit=limit,
                client_id=client_id,
                period_id=period_id,
                processing_status=processing_status,
                sort_by=sort_by,
                sort_order=sort_order,
                enforce_client_grants=enforce_abac,
                actor_membership_id=ctx.active_membership_id,
            )
            return [DocumentResponse.model_validate(d) for d in items], total

    def attach_evidence(
        self, ctx: AuthContext, payload: EvidenceLinkCreateRequest
    ) -> EvidenceLinkResponse:
        AuthorizationService.authorize(ctx, required_permission="documents:upload")
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            doc_repo = DocumentRepository(ts, firm_id)
            doc = doc_repo.get_by_id(payload.document_id)
            if doc is None:
                raise NotFoundError("Document was not found")
            assert_client_abac(ts, ctx, firm_id, doc.client_id, require_write=True)

            if payload.transaction_id is not None:
                tx = TransactionRepository(ts, firm_id).get_by_id(payload.transaction_id)
                if tx is None:
                    raise NotFoundError("Target transaction was not found")
                if tx.client_id != doc.client_id:
                    raise ValidationError("Document and transaction must belong to the same client")

            if payload.exception_id is not None:
                exc = ExceptionRepository(ts, firm_id).get_by_id(payload.exception_id)
                if exc is None:
                    raise NotFoundError("Target exception was not found")
                if exc.client_id != doc.client_id:
                    raise ValidationError("Document and exception must belong to the same client")

            if payload.reconciliation_match_id is not None:
                match = ReconciliationRepository(ts, firm_id).get_match_by_id(
                    payload.reconciliation_match_id
                )
                if match is None:
                    raise NotFoundError("Target reconciliation match was not found")
                if match.client_id != doc.client_id:
                    raise ValidationError(
                        "Document and reconciliation match must belong to the same client"
                    )

            link = doc_repo.create_evidence_link(
                document_id=doc.id,
                transaction_id=payload.transaction_id,
                exception_id=payload.exception_id,
                reconciliation_match_id=payload.reconciliation_match_id,
                linked_by_membership_id=ctx.active_membership_id,
                notes=payload.notes,
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="evidence.linked",
                entity_type="evidence_link",
                entity_id=link.id,
                new_state_ref={
                    "document_id": str(doc.id),
                    "transaction_id": str(payload.transaction_id) if payload.transaction_id else None,
                    "exception_id": str(payload.exception_id) if payload.exception_id else None,
                    "reconciliation_match_id": (
                        str(payload.reconciliation_match_id)
                        if payload.reconciliation_match_id
                        else None
                    ),
                },
            )
            return EvidenceLinkResponse.model_validate(link)

    def soft_delete_document(
        self, ctx: AuthContext, *, document_id: uuid.UUID
    ) -> dict[str, str | bool]:
        AuthorizationService.authorize_any(
            ctx, required_permissions=("documents:upload", "retention:manage")
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            doc = DocumentRepository(ts, firm_id).get_by_id(document_id)
            if doc is None:
                raise NotFoundError("Document was not found")
            assert_client_abac(ts, ctx, firm_id, doc.client_id, require_write=True)
            if doc.legal_hold:
                raise PolicyViolationError(
                    "Document is under legal hold and cannot be deleted"
                )
            doc.deleted_at = datetime.now(timezone.utc)
            doc.processing_status = "archived"
            ts.flush()

            rag_repo = RagDocumentRepository(ts, firm_id)
            rag_repo.soft_delete_source(source_type="document", source_id=doc.id)
            run_ids = list(
                ts.execute(
                    select(ExtractionRun.id).where(
                        ExtractionRun.firm_id == firm_id,
                        ExtractionRun.document_id == doc.id,
                    )
                ).scalars()
            )
            for rid in run_ids:
                rag_repo.soft_delete_source(source_type="invoice", source_id=rid)

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="document.deleted",
                entity_type="document",
                entity_id=doc.id,
                new_state_ref={
                    "deleted": True,
                    "rag_index_removed": True,
                    "invoice_runs_removed": len(run_ids),
                },
            )
            return {"document_id": str(doc.id), "deleted": True}
