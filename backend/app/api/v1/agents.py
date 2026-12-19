"""Versioned /api/v1/ai/workflows endpoints for persistent agentic orchestration and HITL workflows."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.ai.agents.state_machine import WorkflowState, WorkflowType
from app.api.dependencies import (
    get_agent_orchestration_service,
    get_current_auth,
    get_pagination_params,
    get_tool_execution_service,
    require_any_permission,
)
from app.core.exceptions import ConflictError, ValidationError
from app.schemas.agents import (
    AgentWorkflowDetailResponse,
    AgentWorkflowRunResponse,
    AgentWorkflowStepResponse,
    WorkflowApprovalDecisionRequest,
    WorkflowCreateRequest,
    WorkflowTransitionActionRequest,
)
from app.schemas.common import ApiEnvelope, PageMeta, PaginatedResponse, PaginationParams
from app.services.agent_orchestration_service import AgentOrchestrationService
from app.services.auth_service import AuthContext
from app.services.tool_execution_service import ToolExecutionService

router = APIRouter(prefix="/ai/workflows", tags=["AI Agent Workflows"])


@router.post(
    "",
    response_model=ApiEnvelope[AgentWorkflowRunResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create and start (or idempotently replay) a persistent financial agent workflow",
)
def create_workflow(
    payload: WorkflowCreateRequest,
    response: Response,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=4, max_length=160),
    ctx: AuthContext = Depends(get_current_auth),
    service: AgentOrchestrationService = Depends(get_agent_orchestration_service),
) -> ApiEnvelope[AgentWorkflowRunResponse]:
    run, created = service.create_and_start_workflow(
        ctx,
        workflow_type=payload.workflow_type,
        client_id=payload.client_id,
        period_id=payload.period_id,
        exception_id=payload.exception_id,
        document_id=payload.document_id,
        reconciliation_run_id=payload.reconciliation_run_id,
        input_parameters=payload.input_parameters,
        idempotency_key=idempotency_key,
        execute_synchronously=payload.execute_synchronously,
        max_attempts=payload.max_attempts,
        step_timeout_seconds=payload.step_timeout_seconds,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiEnvelope(
        data=AgentWorkflowRunResponse.model_validate(run),
        meta={"idempotent_replay": not created},
    )


@router.get(
    "",
    response_model=PaginatedResponse[AgentWorkflowRunResponse],
    status_code=status.HTTP_200_OK,
    summary="List persistent agent workflow runs within the active firm",
)
def list_workflows(
    client_id: uuid.UUID | None = Query(default=None),
    workflow_type: WorkflowType | None = Query(default=None),
    current_state: WorkflowState | None = Query(default=None),
    pagination: PaginationParams = Depends(get_pagination_params),
    ctx: AuthContext = Depends(
        require_any_permission(
            "exceptions:read", "reconciliation:read", "documents:read", "audit:read"
        )
    ),
    service: AgentOrchestrationService = Depends(get_agent_orchestration_service),
) -> PaginatedResponse[AgentWorkflowRunResponse]:
    rows, total = service.list_workflows(
        ctx,
        offset=pagination.offset,
        limit=pagination.limit,
        client_id=client_id,
        workflow_type=workflow_type,
        current_state=current_state,
    )
    total_pages = (total + pagination.page_size - 1) // pagination.page_size if total else 0
    return PaginatedResponse(
        data=[AgentWorkflowRunResponse.model_validate(r) for r in rows],
        pagination=PageMeta(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
            total_pages=total_pages,
        ),
    )


@router.get(
    "/{workflow_id}",
    response_model=ApiEnvelope[AgentWorkflowDetailResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve workflow status, checkpoints, report, and chronological step history",
)
def get_workflow_detail(
    workflow_id: uuid.UUID,
    ctx: AuthContext = Depends(get_current_auth),
    service: AgentOrchestrationService = Depends(get_agent_orchestration_service),
) -> ApiEnvelope[AgentWorkflowDetailResponse]:
    run, steps = service.get_workflow(ctx, workflow_id=workflow_id)
    return ApiEnvelope(
        data=AgentWorkflowDetailResponse(
            workflow=AgentWorkflowRunResponse.model_validate(run),
            steps=[AgentWorkflowStepResponse.model_validate(s) for s in steps],
        )
    )


@router.get(
    "/{workflow_id}/steps",
    response_model=ApiEnvelope[list[AgentWorkflowStepResponse]],
    status_code=status.HTTP_200_OK,
    summary="Retrieve immutable execution step provenance and citations for a workflow",
)
def get_workflow_steps(
    workflow_id: uuid.UUID,
    ctx: AuthContext = Depends(get_current_auth),
    service: AgentOrchestrationService = Depends(get_agent_orchestration_service),
) -> ApiEnvelope[list[AgentWorkflowStepResponse]]:
    _, steps = service.get_workflow(ctx, workflow_id=workflow_id)
    return ApiEnvelope(data=[AgentWorkflowStepResponse.model_validate(s) for s in steps])


@router.post(
    "/{workflow_id}/pause",
    response_model=ApiEnvelope[AgentWorkflowRunResponse],
    status_code=status.HTTP_200_OK,
    summary="Pause an active workflow and persist its checkpoint",
)
def pause_workflow(
    workflow_id: uuid.UUID,
    payload: WorkflowTransitionActionRequest,
    ctx: AuthContext = Depends(get_current_auth),
    service: AgentOrchestrationService = Depends(get_agent_orchestration_service),
) -> ApiEnvelope[AgentWorkflowRunResponse]:
    if payload.version is None:
        raise ValidationError("version is required for optimistic locking on pause")
    run = service.pause_workflow(ctx, workflow_id=workflow_id, version=payload.version)
    return ApiEnvelope(data=AgentWorkflowRunResponse.model_validate(run))


@router.post(
    "/{workflow_id}/resume",
    response_model=ApiEnvelope[AgentWorkflowDetailResponse],
    status_code=status.HTTP_200_OK,
    summary="Revalidate authorization and resume a paused, interrupted, or approved workflow",
)
def resume_workflow(
    workflow_id: uuid.UUID,
    payload: WorkflowTransitionActionRequest | None = None,
    ctx: AuthContext = Depends(get_current_auth),
    service: AgentOrchestrationService = Depends(get_agent_orchestration_service),
) -> ApiEnvelope[AgentWorkflowDetailResponse]:
    ver = payload.version if payload else None
    service.resume_workflow(ctx, workflow_id=workflow_id, version=ver)
    run, steps = service.get_workflow(ctx, workflow_id=workflow_id)
    return ApiEnvelope(
        data=AgentWorkflowDetailResponse(
            workflow=AgentWorkflowRunResponse.model_validate(run),
            steps=[AgentWorkflowStepResponse.model_validate(s) for s in steps],
        )
    )


@router.post(
    "/{workflow_id}/cancel",
    response_model=ApiEnvelope[AgentWorkflowRunResponse],
    status_code=status.HTTP_200_OK,
    summary="Cancel a non-terminal workflow",
)
def cancel_workflow(
    workflow_id: uuid.UUID,
    payload: WorkflowTransitionActionRequest,
    ctx: AuthContext = Depends(get_current_auth),
    service: AgentOrchestrationService = Depends(get_agent_orchestration_service),
) -> ApiEnvelope[AgentWorkflowRunResponse]:
    if payload.version is None:
        raise ValidationError("version is required for optimistic locking on cancel")
    run = service.cancel_workflow(
        ctx,
        workflow_id=workflow_id,
        version=payload.version,
        reason=payload.reason or "Cancelled by operator",
    )
    return ApiEnvelope(data=AgentWorkflowRunResponse.model_validate(run))


@router.post(
    "/{workflow_id}/approvals/{approval_id}/decide",
    response_model=ApiEnvelope[AgentWorkflowDetailResponse],
    status_code=status.HTTP_200_OK,
    summary="Approve or reject a workflow's pending HITL tool action (SoD enforced) and optionally resume",
)
def decide_workflow_approval(
    workflow_id: uuid.UUID,
    approval_id: uuid.UUID,
    payload: WorkflowApprovalDecisionRequest,
    ctx: AuthContext = Depends(get_current_auth),
    workflow_service: AgentOrchestrationService = Depends(get_agent_orchestration_service),
    tool_service: ToolExecutionService = Depends(get_tool_execution_service),
) -> ApiEnvelope[AgentWorkflowDetailResponse]:
    run, _ = workflow_service.get_workflow(ctx, workflow_id=workflow_id)
    if run.pending_approval_request_id != approval_id:
        raise ConflictError("Approval ID does not match workflow's pending approval request")

    tool_service.decide_approval(
        ctx,
        approval_request_id=approval_id,
        decision=payload.decision,
        decision_notes=payload.decision_notes,
        execute_immediately=False,
    )
    if payload.resume_immediately or payload.decision == "rejected":
        workflow_service.resume_workflow(ctx, workflow_id=workflow_id)

    updated_run, steps = workflow_service.get_workflow(ctx, workflow_id=workflow_id)
    return ApiEnvelope(
        data=AgentWorkflowDetailResponse(
            workflow=AgentWorkflowRunResponse.model_validate(updated_run),
            steps=[AgentWorkflowStepResponse.model_validate(s) for s in steps],
        )
    )
