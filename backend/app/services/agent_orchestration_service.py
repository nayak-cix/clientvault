"""Persistent, checkpointed, recoverable state-machine orchestrator for Phase 3 agents."""

from __future__ import annotations

import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.ai.agents import (
    ACTIVE_PIPELINE_ORDER,
    AGENT_REGISTRY,
    TERMINAL_WORKFLOW_STATES,
    AgentRuntimeContext,
    AgentStepResult,
    BaseFinancialAgent,
    validate_workflow_transition,
)
from app.ai.models_adapter import ModelProvider
from app.ai.tools.handlers import assert_client_abac_access
from app.core.config import AppSettings
from app.core.exceptions import (
    AuthorizationError,
    ClientVaultError,
    ConflictError,
    NotFoundError,
    PolicyViolationError,
    ServiceUnavailableError,
    ValidationError,
)
from app.db.models.agents import AgentWorkflowRun, AgentWorkflowStep
from app.db.session import tenant_session
from app.observability.metrics import ObservabilityRegistry
from app.repositories.agents import AgentWorkflowRepository, AgentWorkflowStepRepository
from app.repositories.clients import ClientRepository
from app.repositories.documents import DocumentRepository
from app.repositories.exceptions import ExceptionRepository
from app.repositories.idempotency import canonical_request_hash, validate_idempotency_key
from app.repositories.periods import PeriodRepository
from app.repositories.reconciliations import ReconciliationRepository
from app.repositories.tools import ToolApprovalRepository
from app.security.audit import AuditService
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService
from app.services.tool_execution_service import ToolExecutionService

logger = logging.getLogger("clientvault.ai.orchestrator")

_WORKFLOW_START_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "financial_investigation": ("exceptions:investigate", "exceptions:read"),
    "reconciliation_investigation": ("reconciliation:run", "reconciliation:read"),
    "document_intelligence": ("documents:upload", "documents:read"),
    "close_coordination": ("reconciliation:read", "close:signoff", "exceptions:read"),
}


def _dedupe_str_list(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _build_final_report(
    run: AgentWorkflowRun, *, bundle: dict[str, Any], execution_outcome: dict[str, Any] | None = None
) -> dict[str, Any]:
    return {
        "workflow_run_id": str(run.id),
        "workflow_type": run.workflow_type,
        "client_id": str(run.client_id),
        "period_id": str(run.period_id) if run.period_id else None,
        "advisory_only": True,
        "autonomous_financial_mutation_blocked": True,
        "verified_facts": list(bundle.get("verified_facts") or []),
        "retrieved_citations": list(bundle.get("retrieved_citations") or []),
        "model_hypotheses": list(bundle.get("model_hypotheses") or []),
        "recommendations": list(bundle.get("recommendations") or []),
        "injection_signals": list(bundle.get("injection_signals") or []),
        "tool_execution_ids": list(bundle.get("tool_execution_ids") or []),
        "pending_approval_request_id": (
            str(run.pending_approval_request_id)
            if run.pending_approval_request_id
            else None
        ),
        "approved_action_outcome": execution_outcome,
    }


class AgentOrchestrationService:
    """State-machine orchestrator coordinating governed agents exclusively through ToolExecutionService."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        settings: AppSettings,
        tool_service: ToolExecutionService,
        model_provider: ModelProvider,
        observability: ObservabilityRegistry | None = None,
        agent_registry: dict[str, BaseFinancialAgent] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._tool_service = tool_service
        self._model = model_provider
        self._observability = observability
        self._agents = agent_registry or AGENT_REGISTRY

    def _get_agent(self, workflow_type: str) -> BaseFinancialAgent:
        agent = self._agents.get(workflow_type)
        if agent is None:
            raise ValidationError(f"Unsupported workflow_type '{workflow_type}'")
        return agent

    def _authorize_workflow_access(
        self,
        session: Session,
        ctx: AuthContext,
        *,
        firm_id: uuid.UUID,
        workflow_type: str,
        client_id: uuid.UUID,
        require_write: bool,
    ) -> None:
        perms = (
            _WORKFLOW_START_PERMISSIONS.get(workflow_type, ("reconciliation:read",))
            if require_write
            else ("exceptions:read", "reconciliation:read", "documents:read", "audit:read")
        )
        AuthorizationService.authorize_any(ctx, required_permissions=perms)
        assert_client_abac_access(
            session,
            ctx=ctx,
            firm_id=firm_id,
            client_id=client_id,
            settings=self._settings,
            require_write=require_write,
        )

    def create_and_start_workflow(
        self,
        ctx: AuthContext,
        *,
        workflow_type: str,
        client_id: uuid.UUID,
        period_id: uuid.UUID | None = None,
        exception_id: uuid.UUID | None = None,
        document_id: uuid.UUID | None = None,
        reconciliation_run_id: uuid.UUID | None = None,
        input_parameters: dict[str, Any] | None = None,
        idempotency_key: str,
        execute_synchronously: bool = True,
        max_attempts: int = 3,
        step_timeout_seconds: int = 30,
    ) -> tuple[AgentWorkflowRun, bool]:
        """Create a persistent workflow run (idempotent) and optionally execute its pipeline."""
        self._get_agent(workflow_type)
        idem = validate_idempotency_key(idempotency_key)
        params = dict(input_parameters or {})
        req_hash = canonical_request_hash(
            {
                "workflow_type": workflow_type,
                "client_id": str(client_id),
                "period_id": str(period_id) if period_id else None,
                "exception_id": str(exception_id) if exception_id else None,
                "document_id": str(document_id) if document_id else None,
                "reconciliation_run_id": (
                    str(reconciliation_run_id) if reconciliation_run_id else None
                ),
                "input_parameters": params,
            }
        )

        firm_id = ctx.active_firm_id
        AuthorizationService.authorize(ctx)
        assert firm_id is not None and ctx.active_membership_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            self._authorize_workflow_access(
                ts,
                ctx,
                firm_id=firm_id,
                workflow_type=workflow_type,
                client_id=client_id,
                require_write=True,
            )
            wf_repo = AgentWorkflowRepository(ts, firm_id)
            existing = wf_repo.get_by_idempotency_key(
                workflow_type=workflow_type, idempotency_key=idem
            )
            if existing is not None:
                if existing.request_hash != req_hash:
                    raise ConflictError(
                        "Idempotency-Key already used with different workflow parameters"
                    )
                return existing, False

            if ClientRepository(ts, firm_id).get_by_id(client_id) is None:
                raise NotFoundError("Client was not found")
            if period_id is not None:
                per = PeriodRepository(ts, firm_id).get_by_id(period_id)
                if per is None or per.client_id != client_id:
                    raise ValidationError("period_id must belong to client_id")
            if exception_id is not None:
                exc = ExceptionRepository(ts, firm_id).get_by_id(exception_id)
                if exc is None or exc.client_id != client_id:
                    raise ValidationError("exception_id must belong to client_id")
            if document_id is not None:
                doc = DocumentRepository(ts, firm_id).get_by_id(document_id)
                if doc is None or doc.client_id != client_id:
                    raise ValidationError("document_id must belong to client_id")
            if reconciliation_run_id is not None:
                rr = ReconciliationRepository(ts, firm_id).get_run_by_id(
                    reconciliation_run_id
                )
                if rr is None or rr.client_id != client_id:
                    raise ValidationError(
                        "reconciliation_run_id must belong to client_id"
                    )
            if workflow_type == "document_intelligence" and document_id is None:
                raise ValidationError(
                    "document_id is required for document_intelligence workflow"
                )

            run = wf_repo.create_run(
                client_id=client_id,
                period_id=period_id,
                exception_id=exception_id,
                document_id=document_id,
                reconciliation_run_id=reconciliation_run_id,
                workflow_type=workflow_type,
                idempotency_key=idem,
                request_hash=req_hash,
                initiated_by_membership_id=ctx.active_membership_id,
                input_parameters=params,
                max_attempts=max_attempts,
                step_timeout_seconds=step_timeout_seconds,
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="agent.workflow.created",
                entity_type="agent_workflow_run",
                entity_id=run.id,
                new_state_ref={
                    "workflow_type": run.workflow_type,
                    "client_id": str(client_id),
                    "current_state": run.current_state,
                },
            )
            run_id = run.id

        if execute_synchronously:
            run = self._execute_pipeline(ctx, workflow_id=run_id)
        else:
            with tenant_session(self._session_factory, firm_id) as ts:
                run = AgentWorkflowRepository(ts, firm_id).get_by_id(run_id)
                assert run is not None
        return run, True

    def _run_stage_with_timeout(
        self,
        agent: BaseFinancialAgent,
        rctx: AgentRuntimeContext,
        *,
        stage: str,
        evidence_bundle: dict[str, Any],
        timeout_seconds: int,
    ) -> AgentStepResult:
        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(
                agent.run_stage,
                rctx,
                stage=stage,
                evidence_bundle=evidence_bundle,
            )
            try:
                return fut.result(timeout=float(timeout_seconds))
            except FuturesTimeoutError as exc:
                raise TimeoutError(
                    f"Agent '{agent.agent_name}' stage '{stage}' timed out after {timeout_seconds}s"
                ) from exc

    def _execute_pipeline(
        self, ctx: AuthContext, *, workflow_id: uuid.UUID
    ) -> AgentWorkflowRun:
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            run = AgentWorkflowRepository(ts, firm_id).get_by_id(
                workflow_id, for_update=True
            )
            if run is None:
                raise NotFoundError("Workflow run was not found")
            self._authorize_workflow_access(
                ts,
                ctx,
                firm_id=firm_id,
                workflow_type=run.workflow_type,
                client_id=run.client_id,
                require_write=True,
            )
            if run.current_state in TERMINAL_WORKFLOW_STATES:
                return run
            if run.current_state in ("paused", "awaiting_approval"):
                return run
            if run.started_at is None:
                run.started_at = datetime.now(timezone.utc)
                ts.flush()

            agent = self._get_agent(run.workflow_type)
            rctx = AgentRuntimeContext(
                auth=ctx,
                session_factory=self._session_factory,
                settings=self._settings,
                tool_service=self._tool_service,
                model_provider=self._model,
                observability=self._observability,
                workflow_run_id=run.id,
                client_id=run.client_id,
                period_id=run.period_id,
                exception_id=run.exception_id,
                document_id=run.document_id,
                reconciliation_run_id=run.reconciliation_run_id,
                input_parameters=dict(run.input_parameters or {}),
            )

        for stage in ACTIVE_PIPELINE_ORDER:
            # Check checkpoint & transition atomically before executing stage
            with tenant_session(self._session_factory, firm_id) as ts:
                run = AgentWorkflowRepository(ts, firm_id).get_by_id(
                    workflow_id, for_update=True
                )
                assert run is not None
                if run.current_state in TERMINAL_WORKFLOW_STATES or run.current_state in (
                    "paused",
                    "awaiting_approval",
                ):
                    return run

                completed = list((run.checkpoint_data or {}).get("completed_stages") or [])
                if stage in completed:
                    continue

                prev_state = run.current_state
                if prev_state != stage:
                    validate_workflow_transition(prev_state, stage)
                    run.current_state = stage
                    run.version += 1
                    cp = dict(run.checkpoint_data or {})
                    cp["resume_state"] = stage
                    run.checkpoint_data = cp
                    ts.flush()
                bundle_snapshot = dict(run.evidence_bundle or {})
                max_attempts = run.max_attempts
                timeout_s = run.step_timeout_seconds
                start_attempt = run.attempt_count

            # Execute stage with bounded retries on transient errors
            step_res: AgentStepResult | None = None
            attempt_no = 0
            last_err: Exception | None = None
            while (start_attempt + attempt_no) < max_attempts:
                attempt_no += 1
                t0 = time.perf_counter()
                try:
                    step_res = self._run_stage_with_timeout(
                        agent,
                        rctx,
                        stage=stage,
                        evidence_bundle=bundle_snapshot,
                        timeout_seconds=timeout_s,
                    )
                    latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
                    break
                except (ServiceUnavailableError, TimeoutError) as exc:
                    latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
                    last_err = exc
                    with tenant_session(self._session_factory, firm_id) as ts:
                        run = AgentWorkflowRepository(ts, firm_id).get_by_id(
                            workflow_id, for_update=True
                        )
                        assert run is not None
                        run.attempt_count += 1
                        cur_attempt = run.attempt_count
                        err_code = (
                            "step_timeout"
                            if isinstance(exc, TimeoutError)
                            else "service_unavailable"
                        )
                        fail_step = AgentWorkflowStepRepository(ts, firm_id).append_step(
                            workflow_run_id=run.id,
                            agent_name=agent.agent_name,
                            from_state=stage,
                            to_state=stage,
                            status="failed",
                            latency_ms=latency_ms,
                            attempt_number=cur_attempt,
                            error_code=err_code,
                            error_detail=str(exc),
                        )
                        if self._observability is not None:
                            self._observability.record_trace(
                                firm_id=firm_id,
                                actor_membership_id=ctx.active_membership_id,
                                workflow_run_id=run.id,
                                workflow_step_id=fail_step.id,
                                operation_type="agent_step",
                                provider_name="agent_orchestrator",
                                model_name=agent.agent_name,
                                model_version=run.workflow_type,
                                prompt_version="agent-v1",
                                latency_ms=latency_ms,
                                retry_count=max(0, cur_attempt - 1),
                                status="timed_out" if isinstance(exc, TimeoutError) else "failed",
                                error_category="agent_transient",
                                error_code=err_code,
                                metadata={"stage": stage, "workflow_type": run.workflow_type},
                                session=ts,
                            )
                        if cur_attempt >= run.max_attempts:
                            validate_workflow_transition(run.current_state, "failed")
                            run.current_state = "failed"
                            run.failure_code = err_code
                            run.failure_reason = str(exc)[:500]
                            run.completed_at = datetime.now(timezone.utc)
                            run.version += 1
                            AuditService.record_firm_audit_event(
                                ts,
                                firm_id=firm_id,
                                actor_user_id=ctx.user_id,
                                actor_membership_id=ctx.active_membership_id,
                                actor_role=ctx.active_role_code or "member",
                                action="agent.workflow.failed",
                                entity_type="agent_workflow_run",
                                entity_id=run.id,
                                new_state_ref={
                                    "failure_code": err_code,
                                    "stage": stage,
                                    "attempt_count": cur_attempt,
                                },
                            )
                            ts.flush()
                            raise ServiceUnavailableError(str(exc)) from exc
                    time.sleep(min(1.0, 0.15 * (2 ** (attempt_no - 1))))
                except Exception as exc:
                    latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
                    err_code = (
                        exc.code
                        if isinstance(exc, ClientVaultError)
                        else type(exc).__name__
                    )
                    with tenant_session(self._session_factory, firm_id) as ts:
                        run = AgentWorkflowRepository(ts, firm_id).get_by_id(
                            workflow_id, for_update=True
                        )
                        assert run is not None
                        run.attempt_count += 1
                        AgentWorkflowStepRepository(ts, firm_id).append_step(
                            workflow_run_id=run.id,
                            agent_name=agent.agent_name,
                            from_state=stage,
                            to_state="failed",
                            status="failed",
                            latency_ms=latency_ms,
                            attempt_number=run.attempt_count,
                            error_code=err_code,
                            error_detail=str(exc),
                        )
                        validate_workflow_transition(run.current_state, "failed")
                        run.current_state = "failed"
                        run.failure_code = err_code
                        run.failure_reason = str(exc)[:500]
                        run.completed_at = datetime.now(timezone.utc)
                        run.version += 1
                        AuditService.record_firm_audit_event(
                            ts,
                            firm_id=firm_id,
                            actor_user_id=ctx.user_id,
                            actor_membership_id=ctx.active_membership_id,
                            actor_role=ctx.active_role_code or "member",
                            action="agent.workflow.failed",
                            entity_type="agent_workflow_run",
                            entity_id=run.id,
                            new_state_ref={"failure_code": err_code, "stage": stage},
                        )
                    raise

            if step_res is None:
                assert last_err is not None
                raise last_err

            # Persist checkpoint & immutable step
            with tenant_session(self._session_factory, firm_id) as ts:
                run = AgentWorkflowRepository(ts, firm_id).get_by_id(
                    workflow_id, for_update=True
                )
                assert run is not None
                bundle = dict(run.evidence_bundle or {})
                bundle.update(step_res.evidence_updates)
                bundle["verified_facts"] = list(bundle.get("verified_facts") or []) + list(
                    step_res.verified_facts
                )
                bundle["retrieved_citations"] = list(
                    bundle.get("retrieved_citations") or []
                ) + list(step_res.citations)
                bundle["model_hypotheses"] = list(
                    bundle.get("model_hypotheses") or []
                ) + list(step_res.model_hypotheses)
                bundle["recommendations"] = list(
                    bundle.get("recommendations") or []
                ) + list(step_res.recommendations)
                bundle["injection_signals"] = _dedupe_str_list(
                    list(bundle.get("injection_signals") or [])
                    + list(step_res.injection_signals)
                )
                bundle["tool_execution_ids"] = _dedupe_str_list(
                    list(bundle.get("tool_execution_ids") or [])
                    + list(step_res.tool_execution_ids)
                )
                run.evidence_bundle = bundle

                cp = dict(run.checkpoint_data or {})
                done_stages = list(cp.get("completed_stages") or [])
                if stage not in done_stages:
                    done_stages.append(stage)
                cp["completed_stages"] = done_stages

                if step_res.pending_approval_request_id is not None:
                    to_state = "awaiting_approval"
                    step_status = "waiting_approval"
                    validate_workflow_transition(run.current_state, to_state)
                    run.current_state = to_state
                    run.pending_approval_request_id = step_res.pending_approval_request_id
                    run.requires_human_approval = True
                    cp["resume_state"] = "awaiting_approval"
                    run.final_report = _build_final_report(run, bundle=bundle)
                    audit_action = "agent.workflow.awaiting_approval"
                elif stage == "recommending":
                    to_state = "completed"
                    step_status = "succeeded"
                    validate_workflow_transition(run.current_state, to_state)
                    run.current_state = to_state
                    run.completed_at = datetime.now(timezone.utc)
                    cp["resume_state"] = "completed"
                    run.final_report = _build_final_report(run, bundle=bundle)
                    audit_action = "agent.workflow.completed"
                else:
                    next_idx = ACTIVE_PIPELINE_ORDER.index(stage) + 1
                    to_state = ACTIVE_PIPELINE_ORDER[next_idx]
                    step_status = "succeeded"
                    cp["resume_state"] = to_state
                    audit_action = None

                run.checkpoint_data = cp
                run.version += 1

                step_row = AgentWorkflowStepRepository(ts, firm_id).append_step(
                    workflow_run_id=run.id,
                    agent_name=step_res.agent_name,
                    from_state=stage,
                    to_state=to_state,
                    status=step_status,
                    tool_execution_ids=step_res.tool_execution_ids,
                    model_provider=step_res.model_provider,
                    model_name=step_res.model_name,
                    prompt_version=step_res.prompt_version,
                    input_summary={"stage": stage},
                    output_summary=step_res.output_summary,
                    citations=step_res.citations,
                    token_usage=step_res.token_usage,
                    latency_ms=latency_ms,
                    attempt_number=max(1, attempt_no),
                )
                if self._observability is not None:
                    tok = step_res.token_usage or {}
                    self._observability.record_trace(
                        firm_id=firm_id,
                        actor_membership_id=ctx.active_membership_id,
                        workflow_run_id=run.id,
                        workflow_step_id=step_row.id,
                        operation_type="agent_step",
                        provider_name=step_res.model_provider or "deterministic",
                        model_name=step_res.model_name or step_res.agent_name,
                        model_version=run.workflow_type,
                        prompt_version=step_res.prompt_version or "agent-v1",
                        prompt_tokens=int(tok.get("prompt_tokens", 0) or 0),
                        completion_tokens=int(tok.get("completion_tokens", 0) or 0),
                        latency_ms=latency_ms,
                        retry_count=max(0, attempt_no - 1),
                        status=(
                            "pending_approval"
                            if step_status == "waiting_approval"
                            else "succeeded"
                        ),
                        rag_metadata={"citation_count": len(step_res.citations)},
                        metadata={
                            "agent_name": step_res.agent_name,
                            "from_state": stage,
                            "to_state": to_state,
                            "tool_execution_count": len(step_res.tool_execution_ids),
                        },
                        session=ts,
                    )
                if audit_action is not None:
                    AuditService.record_firm_audit_event(
                        ts,
                        firm_id=firm_id,
                        actor_user_id=ctx.user_id,
                        actor_membership_id=ctx.active_membership_id,
                        actor_role=ctx.active_role_code or "member",
                        action=audit_action,
                        entity_type="agent_workflow_run",
                        entity_id=run.id,
                        new_state_ref={
                            "current_state": run.current_state,
                            "version": run.version,
                        },
                    )
                ts.flush()
                if run.current_state in ("awaiting_approval", "completed"):
                    return run

        with tenant_session(self._session_factory, firm_id) as ts:
            run = AgentWorkflowRepository(ts, firm_id).get_by_id(workflow_id)
            assert run is not None
            return run

    def pause_workflow(
        self, ctx: AuthContext, *, workflow_id: uuid.UUID, version: int
    ) -> AgentWorkflowRun:
        firm_id = ctx.active_firm_id
        AuthorizationService.authorize(ctx)
        assert firm_id is not None and ctx.active_membership_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            run = AgentWorkflowRepository(ts, firm_id).get_by_id(
                workflow_id, for_update=True
            )
            if run is None:
                raise NotFoundError("Workflow run was not found")
            self._authorize_workflow_access(
                ts,
                ctx,
                firm_id=firm_id,
                workflow_type=run.workflow_type,
                client_id=run.client_id,
                require_write=True,
            )
            if run.version != version:
                raise ConflictError("Workflow version conflict")
            prev = run.current_state
            validate_workflow_transition(prev, "paused")
            cp = dict(run.checkpoint_data or {})
            cp["resume_state"] = prev
            run.checkpoint_data = cp
            run.current_state = "paused"
            run.paused_at = datetime.now(timezone.utc)
            run.version += 1
            AgentWorkflowStepRepository(ts, firm_id).append_step(
                workflow_run_id=run.id,
                agent_name="AgentOrchestrator",
                from_state=prev,
                to_state="paused",
                status="paused",
                output_summary={"paused_from": prev},
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="agent.workflow.paused",
                entity_type="agent_workflow_run",
                entity_id=run.id,
                new_state_ref={"paused_from": prev, "version": run.version},
            )
            ts.flush()
            ts.refresh(run)
            return run

    def resume_workflow(
        self,
        ctx: AuthContext,
        *,
        workflow_id: uuid.UUID,
        version: int | None = None,
    ) -> AgentWorkflowRun:
        """Revalidate RBAC/ABAC, verify HITL approvals if awaiting_approval, and resume from checkpoint."""
        firm_id = ctx.active_firm_id
        AuthorizationService.authorize(ctx)
        assert firm_id is not None and ctx.active_membership_id is not None

        execute_approval_id: uuid.UUID | None = None
        should_run_pipeline = False

        with tenant_session(self._session_factory, firm_id) as ts:
            run = AgentWorkflowRepository(ts, firm_id).get_by_id(
                workflow_id, for_update=True
            )
            if run is None:
                raise NotFoundError("Workflow run was not found")
            self._authorize_workflow_access(
                ts,
                ctx,
                firm_id=firm_id,
                workflow_type=run.workflow_type,
                client_id=run.client_id,
                require_write=True,
            )
            if version is not None and run.version != version:
                raise ConflictError("Workflow version conflict")
            if run.current_state in TERMINAL_WORKFLOW_STATES:
                raise ConflictError(
                    f"Workflow in terminal state '{run.current_state}' cannot be resumed"
                )

            if run.current_state == "paused":
                resume_target = str(
                    (run.checkpoint_data or {}).get("resume_state") or "gathering_evidence"
                )
                validate_workflow_transition("paused", resume_target)
                run.current_state = resume_target
                run.paused_at = None
                run.version += 1
                AgentWorkflowStepRepository(ts, firm_id).append_step(
                    workflow_run_id=run.id,
                    agent_name="AgentOrchestrator",
                    from_state="paused",
                    to_state=resume_target,
                    status="succeeded",
                    output_summary={"resumed_to": resume_target},
                )
                ts.flush()

            if run.current_state == "awaiting_approval":
                if run.pending_approval_request_id is None:
                    raise ConflictError(
                        "Workflow is awaiting approval without a pending_approval_request_id"
                    )
                appr = ToolApprovalRepository(ts, firm_id).get_by_id(
                    run.pending_approval_request_id
                )
                if appr is None:
                    raise NotFoundError("Linked tool approval request was not found")
                if appr.status == "pending":
                    raise ConflictError(
                        "Workflow cannot resume while tool approval request is still pending"
                    )
                if appr.status == "rejected":
                    validate_workflow_transition("awaiting_approval", "cancelled")
                    run.current_state = "cancelled"
                    run.failure_code = "approval_rejected"
                    run.failure_reason = appr.decision_notes or "Human approval rejected"
                    run.completed_at = datetime.now(timezone.utc)
                    run.version += 1
                    AgentWorkflowStepRepository(ts, firm_id).append_step(
                        workflow_run_id=run.id,
                        agent_name="AgentOrchestrator",
                        from_state="awaiting_approval",
                        to_state="cancelled",
                        status="failed",
                        error_code="approval_rejected",
                        error_detail=run.failure_reason,
                    )
                    AuditService.record_firm_audit_event(
                        ts,
                        firm_id=firm_id,
                        actor_user_id=ctx.user_id,
                        actor_membership_id=ctx.active_membership_id,
                        actor_role=ctx.active_role_code or "member",
                        action="agent.workflow.approval_rejected",
                        entity_type="agent_workflow_run",
                        entity_id=run.id,
                        new_state_ref={"approval_id": str(appr.id)},
                    )
                    ts.flush()
                    ts.refresh(run)
                    return run

                validate_workflow_transition(
                    "awaiting_approval", "executing_approved_action"
                )
                run.current_state = "executing_approved_action"
                run.version += 1
                ts.flush()
                if appr.status == "approved":
                    execute_approval_id = appr.id
                elif appr.status == "executed":
                    # Already executed via /ai/tools/approvals/{id}/decide?execute_immediately=true
                    validate_workflow_transition("executing_approved_action", "completed")
                    run.current_state = "completed"
                    run.completed_at = datetime.now(timezone.utc)
                    bundle = dict(run.evidence_bundle or {})
                    if appr.executed_tool_execution_id:
                        bundle["tool_execution_ids"] = _dedupe_str_list(
                            list(bundle.get("tool_execution_ids") or [])
                            + [str(appr.executed_tool_execution_id)]
                        )
                    run.evidence_bundle = bundle
                    run.final_report = _build_final_report(
                        run,
                        bundle=bundle,
                        execution_outcome={
                            "already_executed": True,
                            "tool_execution_id": str(appr.executed_tool_execution_id),
                        },
                    )
                    run.version += 1
                    AgentWorkflowStepRepository(ts, firm_id).append_step(
                        workflow_run_id=run.id,
                        agent_name="AgentOrchestrator",
                        from_state="executing_approved_action",
                        to_state="completed",
                        status="succeeded",
                        tool_execution_ids=(
                            [str(appr.executed_tool_execution_id)]
                            if appr.executed_tool_execution_id
                            else []
                        ),
                        output_summary={"approval_executed": True},
                    )
                    ts.flush()
                    ts.refresh(run)
                    return run
            elif run.current_state in ("queued", *ACTIVE_PIPELINE_ORDER):
                should_run_pipeline = True

        if execute_approval_id is not None:
            t0 = time.perf_counter()
            outcome = self._tool_service.execute_approved_request(
                ctx, approval_request_id=execute_approval_id
            )
            lat_ms = max(0, int((time.perf_counter() - t0) * 1000))
            with tenant_session(self._session_factory, firm_id) as ts:
                run = AgentWorkflowRepository(ts, firm_id).get_by_id(
                    workflow_id, for_update=True
                )
                assert run is not None
                validate_workflow_transition("executing_approved_action", "completed")
                bundle = dict(run.evidence_bundle or {})
                bundle["tool_execution_ids"] = _dedupe_str_list(
                    list(bundle.get("tool_execution_ids") or [])
                    + [str(outcome.execution_id)]
                )
                run.evidence_bundle = bundle
                run.current_state = "completed"
                run.completed_at = datetime.now(timezone.utc)
                run.final_report = _build_final_report(
                    run, bundle=bundle, execution_outcome=outcome.output
                )
                run.version += 1
                AgentWorkflowStepRepository(ts, firm_id).append_step(
                    workflow_run_id=run.id,
                    agent_name="AgentOrchestrator",
                    from_state="executing_approved_action",
                    to_state="completed",
                    status="succeeded",
                    tool_execution_ids=[str(outcome.execution_id)],
                    output_summary=outcome.output,
                    latency_ms=lat_ms,
                )
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="agent.workflow.completed",
                    entity_type="agent_workflow_run",
                    entity_id=run.id,
                    new_state_ref={
                        "approved_tool_execution_id": str(outcome.execution_id),
                        "version": run.version,
                    },
                )
                ts.flush()
                ts.refresh(run)
                return run

        if should_run_pipeline:
            return self._execute_pipeline(ctx, workflow_id=workflow_id)

        with tenant_session(self._session_factory, firm_id) as ts:
            run = AgentWorkflowRepository(ts, firm_id).get_by_id(workflow_id)
            assert run is not None
            return run

    def cancel_workflow(
        self,
        ctx: AuthContext,
        *,
        workflow_id: uuid.UUID,
        version: int,
        reason: str = "Cancelled by operator",
    ) -> AgentWorkflowRun:
        firm_id = ctx.active_firm_id
        AuthorizationService.authorize(ctx)
        assert firm_id is not None and ctx.active_membership_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            run = AgentWorkflowRepository(ts, firm_id).get_by_id(
                workflow_id, for_update=True
            )
            if run is None:
                raise NotFoundError("Workflow run was not found")
            self._authorize_workflow_access(
                ts,
                ctx,
                firm_id=firm_id,
                workflow_type=run.workflow_type,
                client_id=run.client_id,
                require_write=True,
            )
            if run.version != version:
                raise ConflictError("Workflow version conflict")
            prev = run.current_state
            validate_workflow_transition(prev, "cancelled")
            run.current_state = "cancelled"
            run.failure_code = "cancelled"
            run.failure_reason = reason.strip()[:500]
            run.completed_at = datetime.now(timezone.utc)
            run.version += 1
            AgentWorkflowStepRepository(ts, firm_id).append_step(
                workflow_run_id=run.id,
                agent_name="AgentOrchestrator",
                from_state=prev,
                to_state="cancelled",
                status="skipped",
                output_summary={"cancelled_reason": run.failure_reason},
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="agent.workflow.cancelled",
                entity_type="agent_workflow_run",
                entity_id=run.id,
                new_state_ref={"cancelled_from": prev, "version": run.version},
            )
            ts.flush()
            ts.refresh(run)
            return run

    def get_workflow(
        self, ctx: AuthContext, *, workflow_id: uuid.UUID
    ) -> tuple[AgentWorkflowRun, list[AgentWorkflowStep]]:
        firm_id = ctx.active_firm_id
        AuthorizationService.authorize(ctx)
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            run = AgentWorkflowRepository(ts, firm_id).get_by_id(workflow_id)
            if run is None:
                raise NotFoundError("Workflow run was not found")
            self._authorize_workflow_access(
                ts,
                ctx,
                firm_id=firm_id,
                workflow_type=run.workflow_type,
                client_id=run.client_id,
                require_write=False,
            )
            steps = AgentWorkflowStepRepository(ts, firm_id).list_for_run(run.id)
            return run, steps

    def list_workflows(
        self,
        ctx: AuthContext,
        *,
        offset: int = 0,
        limit: int = 25,
        client_id: uuid.UUID | None = None,
        workflow_type: str | None = None,
        current_state: str | None = None,
    ) -> tuple[list[AgentWorkflowRun], int]:
        AuthorizationService.authorize_any(
            ctx,
            required_permissions=(
                "exceptions:read",
                "reconciliation:read",
                "documents:read",
                "audit:read",
            ),
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            if client_id is not None:
                assert_client_abac_access(
                    ts,
                    ctx=ctx,
                    firm_id=firm_id,
                    client_id=client_id,
                    settings=self._settings,
                    require_write=False,
                )
            return AgentWorkflowRepository(ts, firm_id).list_paginated(
                offset=offset,
                limit=limit,
                client_id=client_id,
                workflow_type=workflow_type,
                current_state=current_state,
            )
