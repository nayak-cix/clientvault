"""Tenant-scoped repositories for immutable tool execution logs and human approval requests."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.logging import redact_sensitive_data
from app.db.models.tools import ToolApprovalRequest, ToolExecution
from app.repositories.base import TenantScopedRepository


class ToolExecutionRepository(TenantScopedRepository[ToolExecution]):
    model = ToolExecution

    def get_by_idempotency_key(
        self, *, tool_name: str, idempotency_key: str
    ) -> ToolExecution | None:
        return self.session.execute(
            select(ToolExecution).where(
                ToolExecution.firm_id == self.firm_id,
                ToolExecution.tool_name == tool_name,
                ToolExecution.idempotency_key == idempotency_key,
                ToolExecution.status.in_(("succeeded", "pending_approval")),
            )
        ).scalar_one_or_none()

    def record_execution(
        self,
        *,
        client_id: uuid.UUID | None,
        actor_membership_id: uuid.UUID | None,
        actor_user_id: uuid.UUID | None,
        tool_name: str,
        tool_version: str,
        access_mode: str,
        idempotency_key: str | None,
        request_hash: str,
        approval_request_id: uuid.UUID | None,
        proposal_source: str,
        input_summary: dict[str, Any],
        output_summary: dict[str, Any],
        status: str,
        error_code: str | None = None,
        error_detail: str | None = None,
        latency_ms: int = 0,
        attempt_count: int = 1,
    ) -> ToolExecution:
        row = ToolExecution(
            firm_id=self.firm_id,
            client_id=client_id,
            actor_membership_id=actor_membership_id,
            actor_user_id=actor_user_id,
            tool_name=tool_name,
            tool_version=tool_version,
            access_mode=access_mode,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            approval_request_id=approval_request_id,
            proposal_source=proposal_source,
            input_summary=redact_sensitive_data(input_summary),
            output_summary=redact_sensitive_data(output_summary),
            status=status,
            error_code=error_code,
            error_detail=error_detail[:500] if error_detail else None,
            latency_ms=max(0, latency_ms),
            attempt_count=max(1, attempt_count),
        )
        self.session.add(row)
        self.session.flush()
        return row

    def list_paginated(
        self,
        *,
        offset: int = 0,
        limit: int = 25,
        tool_name: str | None = None,
        status: str | None = None,
    ) -> tuple[list[ToolExecution], int]:
        stmt = select(ToolExecution).where(ToolExecution.firm_id == self.firm_id)
        if tool_name is not None:
            stmt = stmt.where(ToolExecution.tool_name == tool_name)
        if status is not None:
            stmt = stmt.where(ToolExecution.status == status)
        total = int(
            self.session.execute(
                select(func.count()).select_from(stmt.subquery())
            ).scalar_one()
        )
        rows = list(
            self.session.execute(
                stmt.order_by(ToolExecution.created_at.desc())
                .offset(offset)
                .limit(limit)
            ).scalars()
        )
        return rows, total


class ToolApprovalRepository(TenantScopedRepository[ToolApprovalRequest]):
    model = ToolApprovalRequest

    def create_request(
        self,
        *,
        client_id: uuid.UUID | None,
        requested_by_membership_id: uuid.UUID,
        tool_name: str,
        tool_version: str,
        action_payload: dict[str, Any],
        request_hash: str,
        rationale: str,
        evidence_refs: list[dict[str, Any]],
    ) -> ToolApprovalRequest:
        row = ToolApprovalRequest(
            firm_id=self.firm_id,
            client_id=client_id,
            requested_by_membership_id=requested_by_membership_id,
            tool_name=tool_name,
            tool_version=tool_version,
            action_payload=redact_sensitive_data(action_payload),
            request_hash=request_hash,
            rationale=rationale.strip(),
            evidence_refs=redact_sensitive_data(evidence_refs),
            status="pending",
        )
        self.session.add(row)
        self.session.flush()
        return row

    def get_by_id(
        self, approval_id: uuid.UUID, *, for_update: bool = False
    ) -> ToolApprovalRequest | None:
        stmt = select(ToolApprovalRequest).where(
            ToolApprovalRequest.firm_id == self.firm_id,
            ToolApprovalRequest.id == approval_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def list_paginated(
        self,
        *,
        offset: int = 0,
        limit: int = 25,
        status: str | None = None,
    ) -> tuple[list[ToolApprovalRequest], int]:
        stmt = select(ToolApprovalRequest).where(
            ToolApprovalRequest.firm_id == self.firm_id
        )
        if status is not None:
            stmt = stmt.where(ToolApprovalRequest.status == status)
        total = int(
            self.session.execute(
                select(func.count()).select_from(stmt.subquery())
            ).scalar_one()
        )
        rows = list(
            self.session.execute(
                stmt.order_by(ToolApprovalRequest.created_at.desc())
                .offset(offset)
                .limit(limit)
            ).scalars()
        )
        return rows, total
