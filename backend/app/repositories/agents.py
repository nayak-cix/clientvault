"""Tenant-scoped repositories for persistent agent workflow runs and immutable step provenance."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.logging import redact_sensitive_data
from app.db.models.agents import AgentWorkflowRun, AgentWorkflowStep
from app.repositories.base import TenantScopedRepository


class AgentWorkflowRepository(TenantScopedRepository[AgentWorkflowRun]):
    model = AgentWorkflowRun

    def get_by_id(
        self, workflow_id: uuid.UUID, *, for_update: bool = False
    ) -> AgentWorkflowRun | None:
        stmt = select(AgentWorkflowRun).where(
            AgentWorkflowRun.firm_id == self.firm_id,
            AgentWorkflowRun.id == workflow_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def get_by_idempotency_key(
        self, *, workflow_type: str, idempotency_key: str
    ) -> AgentWorkflowRun | None:
        return self.session.execute(
            select(AgentWorkflowRun).where(
                AgentWorkflowRun.firm_id == self.firm_id,
                AgentWorkflowRun.workflow_type == workflow_type,
                AgentWorkflowRun.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()

    def create_run(
        self,
        *,
        client_id: uuid.UUID,
        period_id: uuid.UUID | None,
        exception_id: uuid.UUID | None,
        document_id: uuid.UUID | None,
        reconciliation_run_id: uuid.UUID | None,
        workflow_type: str,
        idempotency_key: str,
        request_hash: str,
        initiated_by_membership_id: uuid.UUID,
        input_parameters: dict[str, Any],
        max_attempts: int = 3,
        step_timeout_seconds: int = 30,
        background_job_id: uuid.UUID | None = None,
    ) -> AgentWorkflowRun:
        row = AgentWorkflowRun(
            firm_id=self.firm_id,
            client_id=client_id,
            period_id=period_id,
            exception_id=exception_id,
            document_id=document_id,
            reconciliation_run_id=reconciliation_run_id,
            workflow_type=workflow_type,
            current_state="queued",
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            initiated_by_membership_id=initiated_by_membership_id,
            background_job_id=background_job_id,
            input_parameters=redact_sensitive_data(input_parameters),
            checkpoint_data={"completed_stages": [], "resume_state": "gathering_evidence"},
            evidence_bundle={
                "verified_facts": [],
                "retrieved_citations": [],
                "model_hypotheses": [],
                "recommendations": [],
                "injection_signals": [],
                "tool_execution_ids": [],
            },
            max_attempts=max_attempts,
            step_timeout_seconds=step_timeout_seconds,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def list_paginated(
        self,
        *,
        offset: int = 0,
        limit: int = 25,
        client_id: uuid.UUID | None = None,
        workflow_type: str | None = None,
        current_state: str | None = None,
    ) -> tuple[list[AgentWorkflowRun], int]:
        stmt = select(AgentWorkflowRun).where(AgentWorkflowRun.firm_id == self.firm_id)
        if client_id is not None:
            stmt = stmt.where(AgentWorkflowRun.client_id == client_id)
        if workflow_type is not None:
            stmt = stmt.where(AgentWorkflowRun.workflow_type == workflow_type)
        if current_state is not None:
            stmt = stmt.where(AgentWorkflowRun.current_state == current_state)
        total = int(
            self.session.execute(
                select(func.count()).select_from(stmt.subquery())
            ).scalar_one()
        )
        rows = list(
            self.session.execute(
                stmt.order_by(AgentWorkflowRun.created_at.desc())
                .offset(offset)
                .limit(limit)
            ).scalars()
        )
        return rows, total


class AgentWorkflowStepRepository(TenantScopedRepository[AgentWorkflowStep]):
    model = AgentWorkflowStep

    def next_step_order(self, workflow_run_id: uuid.UUID) -> int:
        max_order = self.session.execute(
            select(func.coalesce(func.max(AgentWorkflowStep.step_order), 0)).where(
                AgentWorkflowStep.firm_id == self.firm_id,
                AgentWorkflowStep.workflow_run_id == workflow_run_id,
            )
        ).scalar_one()
        return int(max_order) + 1

    def append_step(
        self,
        *,
        workflow_run_id: uuid.UUID,
        agent_name: str,
        from_state: str,
        to_state: str,
        status: str,
        tool_execution_ids: list[str] | None = None,
        model_provider: str | None = None,
        model_name: str | None = None,
        prompt_version: str | None = None,
        input_summary: dict[str, Any] | None = None,
        output_summary: dict[str, Any] | None = None,
        citations: list[dict[str, Any]] | None = None,
        token_usage: dict[str, Any] | None = None,
        latency_ms: int = 0,
        attempt_number: int = 1,
        error_code: str | None = None,
        error_detail: str | None = None,
    ) -> AgentWorkflowStep:
        order = self.next_step_order(workflow_run_id)
        row = AgentWorkflowStep(
            firm_id=self.firm_id,
            workflow_run_id=workflow_run_id,
            step_order=order,
            agent_name=agent_name,
            from_state=from_state,
            to_state=to_state,
            status=status,
            tool_execution_ids=list(tool_execution_ids or []),
            model_provider=model_provider,
            model_name=model_name,
            prompt_version=prompt_version,
            input_summary=redact_sensitive_data(input_summary or {}),
            output_summary=redact_sensitive_data(output_summary or {}),
            citations=redact_sensitive_data(citations or []),
            token_usage=dict(token_usage or {}),
            latency_ms=max(0, latency_ms),
            attempt_number=max(1, attempt_number),
            error_code=error_code,
            error_detail=error_detail[:500] if error_detail else None,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def list_for_run(self, workflow_run_id: uuid.UUID) -> list[AgentWorkflowStep]:
        return list(
            self.session.execute(
                select(AgentWorkflowStep)
                .where(
                    AgentWorkflowStep.firm_id == self.firm_id,
                    AgentWorkflowStep.workflow_run_id == workflow_run_id,
                )
                .order_by(AgentWorkflowStep.step_order.asc())
            ).scalars()
        )
