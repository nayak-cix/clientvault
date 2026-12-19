"""Tenant-scoped ExceptionRecord, AssignmentRecord, and Comment repository (Domain E)."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import ValidationError
from app.db.models.governance import AuditEvent
from app.db.models.operations import (
    AssignmentRecord,
    Comment,
    EvidenceLink,
    ExceptionRecord,
)
from app.db.models.rag import ClientAccessGrant
from app.repositories.base import TenantScopedRepository

_EXCEPTION_SORT_COLUMNS = {
    "created_at": ExceptionRecord.created_at,
    "ageing_started_at": ExceptionRecord.ageing_started_at,
    "severity": ExceptionRecord.severity,
    "status": ExceptionRecord.status,
    "impact_amount": ExceptionRecord.impact_amount,
}


class ExceptionRepository(TenantScopedRepository[ExceptionRecord]):
    model = ExceptionRecord

    def get_by_id(
        self, exception_id: uuid.UUID, *, for_update: bool = False
    ) -> ExceptionRecord | None:
        stmt = select(ExceptionRecord).where(
            ExceptionRecord.firm_id == self.firm_id,
            ExceptionRecord.id == exception_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def create(
        self,
        *,
        client_id: uuid.UUID,
        period_id: uuid.UUID,
        financial_account_id: uuid.UUID | None,
        reconciliation_match_id: uuid.UUID | None,
        transaction_id: uuid.UUID | None,
        exception_ref: str,
        title: str,
        flagged_reason: str,
        required_action: str,
        classification: str,
        severity: str,
        materiality: str,
        impact_amount: Decimal,
        currency: str,
    ) -> ExceptionRecord:
        exc = ExceptionRecord(
            firm_id=self.firm_id,
            client_id=client_id,
            period_id=period_id,
            financial_account_id=financial_account_id,
            reconciliation_match_id=reconciliation_match_id,
            transaction_id=transaction_id,
            exception_ref=exception_ref.strip(),
            title=title.strip(),
            flagged_reason=flagged_reason.strip(),
            required_action=required_action.strip(),
            classification=classification,
            severity=severity,
            materiality=materiality,
            impact_amount=impact_amount,
            currency=currency,
            status="open",
        )
        self.session.add(exc)
        self.session.flush()
        return exc

    def list_paginated(
        self,
        *,
        offset: int,
        limit: int,
        client_id: uuid.UUID | None = None,
        period_id: uuid.UUID | None = None,
        severity: str | None = None,
        classification: str | None = None,
        status: str | None = None,
        sort_by: str = "ageing_started_at",
        sort_order: str = "desc",
        enforce_client_grants: bool = False,
        actor_membership_id: uuid.UUID | None = None,
    ) -> tuple[list[ExceptionRecord], int]:
        if sort_by not in _EXCEPTION_SORT_COLUMNS:
            raise ValidationError(f"Unsupported sort_by field '{sort_by}'")
        sort_col = _EXCEPTION_SORT_COLUMNS[sort_by]
        order_expr = sort_col.asc() if sort_order == "asc" else sort_col.desc()

        base = select(ExceptionRecord).where(ExceptionRecord.firm_id == self.firm_id)
        if client_id is not None:
            base = base.where(ExceptionRecord.client_id == client_id)
        if period_id is not None:
            base = base.where(ExceptionRecord.period_id == period_id)
        if severity is not None:
            base = base.where(ExceptionRecord.severity == severity)
        if classification is not None:
            base = base.where(ExceptionRecord.classification == classification)
        if status is not None:
            base = base.where(ExceptionRecord.status == status)
        if enforce_client_grants:
            if actor_membership_id is None:
                return [], 0
            base = base.where(
                select(ClientAccessGrant.id)
                .where(
                    ClientAccessGrant.firm_id == self.firm_id,
                    ClientAccessGrant.membership_id == actor_membership_id,
                    ClientAccessGrant.client_id == ExceptionRecord.client_id,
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

    def add_assignment(
        self,
        *,
        exception_id: uuid.UUID,
        assigned_to_membership_id: uuid.UUID | None,
        assigned_by_membership_id: uuid.UUID,
        reason: str | None,
    ) -> AssignmentRecord:
        rec = AssignmentRecord(
            firm_id=self.firm_id,
            exception_id=exception_id,
            assigned_to_membership_id=assigned_to_membership_id,
            assigned_by_membership_id=assigned_by_membership_id,
            reason=reason.strip() if reason else None,
        )
        self.session.add(rec)
        self.session.flush()
        return rec

    def add_comment(
        self,
        *,
        exception_id: uuid.UUID,
        author_membership_id: uuid.UUID,
        body: str,
    ) -> Comment:
        comment = Comment(
            firm_id=self.firm_id,
            target_type="exception",
            target_id=exception_id,
            author_membership_id=author_membership_id,
            body=body.strip(),
        )
        self.session.add(comment)
        self.session.flush()
        return comment

    def get_activity_history(
        self, exception_id: uuid.UUID
    ) -> tuple[
        list[AssignmentRecord], list[Comment], list[EvidenceLink], list[AuditEvent]
    ]:
        assignments = list(
            self.session.execute(
                select(AssignmentRecord)
                .where(
                    AssignmentRecord.firm_id == self.firm_id,
                    AssignmentRecord.exception_id == exception_id,
                )
                .order_by(AssignmentRecord.assigned_at.asc())
            )
            .scalars()
            .all()
        )
        comments = list(
            self.session.execute(
                select(Comment)
                .where(
                    Comment.firm_id == self.firm_id,
                    Comment.target_type == "exception",
                    Comment.target_id == exception_id,
                )
                .order_by(Comment.created_at.asc())
            )
            .scalars()
            .all()
        )
        evidence = list(
            self.session.execute(
                select(EvidenceLink)
                .where(
                    EvidenceLink.firm_id == self.firm_id,
                    EvidenceLink.exception_id == exception_id,
                )
                .order_by(EvidenceLink.created_at.asc())
            )
            .scalars()
            .all()
        )
        audits = list(
            self.session.execute(
                select(AuditEvent)
                .where(
                    AuditEvent.firm_id == self.firm_id,
                    AuditEvent.entity_type == "exception",
                    AuditEvent.entity_id == exception_id,
                )
                .order_by(AuditEvent.occurred_at.asc())
            )
            .scalars()
            .all()
        )
        return assignments, comments, evidence, audits
