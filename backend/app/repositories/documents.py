"""Tenant-scoped Document and EvidenceLink repository (Domain D)."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import ValidationError
from app.db.models.operations import Document, EvidenceLink
from app.db.models.rag import ClientAccessGrant
from app.repositories.base import TenantScopedRepository

_DOC_SORT_COLUMNS = {
    "created_at": Document.created_at,
    "original_filename": Document.original_filename,
    "byte_size": Document.byte_size,
    "processing_status": Document.processing_status,
}


class DocumentRepository(TenantScopedRepository[Document]):
    model = Document

    def get_by_id(self, document_id: uuid.UUID) -> Document | None:
        return self.session.execute(
            select(Document).where(
                Document.firm_id == self.firm_id,
                Document.id == document_id,
                Document.deleted_at.is_(None),
            )
        ).scalar_one_or_none()

    def register(
        self,
        *,
        client_id: uuid.UUID,
        period_id: uuid.UUID | None,
        storage_backend: str,
        storage_key: str,
        original_filename: str,
        mime_type: str,
        byte_size: int,
        sha256_digest: str,
        encryption_key_id: str,
        uploaded_by_membership_id: uuid.UUID,
        processing_status: str,
        legal_hold: bool,
    ) -> Document:
        doc = Document(
            firm_id=self.firm_id,
            client_id=client_id,
            period_id=period_id,
            storage_backend=storage_backend,
            storage_key=storage_key,
            original_filename=original_filename,
            mime_type=mime_type,
            byte_size=byte_size,
            sha256_digest=sha256_digest,
            encryption_key_id=encryption_key_id,
            encryption_algo="NONE",
            uploaded_by_membership_id=uploaded_by_membership_id,
            processing_status=processing_status,
            legal_hold=legal_hold,
        )
        self.session.add(doc)
        self.session.flush()
        return doc

    def list_paginated(
        self,
        *,
        offset: int,
        limit: int,
        client_id: uuid.UUID | None = None,
        period_id: uuid.UUID | None = None,
        processing_status: str | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        enforce_client_grants: bool = False,
        actor_membership_id: uuid.UUID | None = None,
    ) -> tuple[list[Document], int]:
        if sort_by not in _DOC_SORT_COLUMNS:
            raise ValidationError(f"Unsupported sort_by field '{sort_by}'")
        sort_col = _DOC_SORT_COLUMNS[sort_by]
        order_expr = sort_col.asc() if sort_order == "asc" else sort_col.desc()

        base = select(Document).where(
            Document.firm_id == self.firm_id,
            Document.deleted_at.is_(None),
        )
        if client_id is not None:
            base = base.where(Document.client_id == client_id)
        if period_id is not None:
            base = base.where(Document.period_id == period_id)
        if processing_status is not None:
            base = base.where(Document.processing_status == processing_status)
        if enforce_client_grants:
            if actor_membership_id is None:
                return [], 0
            base = base.where(
                select(ClientAccessGrant.id)
                .where(
                    ClientAccessGrant.firm_id == self.firm_id,
                    ClientAccessGrant.membership_id == actor_membership_id,
                    ClientAccessGrant.client_id == Document.client_id,
                )
                .exists()
            )

        total = int(
            self.session.execute(
                select(func.count()).select_from(base.subquery())
            ).scalar_one()
        )
        items = list(
            self.session.execute(base.order_by(order_expr).offset(offset).limit(limit))
            .scalars()
            .all()
        )
        return items, total

    def create_evidence_link(
        self,
        *,
        document_id: uuid.UUID,
        transaction_id: uuid.UUID | None,
        exception_id: uuid.UUID | None,
        reconciliation_match_id: uuid.UUID | None,
        linked_by_membership_id: uuid.UUID,
        notes: str | None,
    ) -> EvidenceLink:
        link = EvidenceLink(
            firm_id=self.firm_id,
            document_id=document_id,
            transaction_id=transaction_id,
            exception_id=exception_id,
            reconciliation_match_id=reconciliation_match_id,
            linked_by_membership_id=linked_by_membership_id,
            notes=notes.strip() if notes else None,
        )
        self.session.add(link)
        self.session.flush()
        return link

    def list_evidence_links(
        self,
        *,
        document_id: uuid.UUID | None = None,
        transaction_id: uuid.UUID | None = None,
        exception_id: uuid.UUID | None = None,
        reconciliation_match_id: uuid.UUID | None = None,
    ) -> list[EvidenceLink]:
        stmt = select(EvidenceLink).where(EvidenceLink.firm_id == self.firm_id)
        if document_id is not None:
            stmt = stmt.where(EvidenceLink.document_id == document_id)
        if transaction_id is not None:
            stmt = stmt.where(EvidenceLink.transaction_id == transaction_id)
        if exception_id is not None:
            stmt = stmt.where(EvidenceLink.exception_id == exception_id)
        if reconciliation_match_id is not None:
            stmt = stmt.where(
                EvidenceLink.reconciliation_match_id == reconciliation_match_id
            )
        return list(
            self.session.execute(stmt.order_by(EvidenceLink.created_at.asc()))
            .scalars()
            .all()
        )
