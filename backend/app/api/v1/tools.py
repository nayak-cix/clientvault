"""Versioned /api/v1/ai/tools endpoints for governed tool registry, execution, proposals, and approvals."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.dependencies import (
    get_current_auth,
    get_pagination_params,
    get_tool_execution_service,
    require_any_permission,
)
from app.schemas.common import ApiEnvelope, PageMeta, PaginatedResponse, PaginationParams
from app.schemas.tools import (
    ToolApprovalDecisionRequest,
    ToolApprovalDecisionResponse,
    ToolApprovalRequestResponse,
    ToolDefinitionResponse,
    ToolExecutionRecordResponse,
    ToolInvokeRequest,
    ToolInvokeResponse,
    ToolProposeRequest,
    ToolProposeResponse,
    ValidatedToolProposalResponse,
)
from app.services.auth_service import AuthContext
from app.services.tool_execution_service import ToolExecutionService

router = APIRouter(prefix="/ai/tools", tags=["AI Secure Tool Calling"])


@router.get(
    "",
    response_model=ApiEnvelope[list[ToolDefinitionResponse]],
    status_code=status.HTTP_200_OK,
    summary="List centrally governed tools, versions, schemas, and actor authorization",
)
def list_tools(
    category: str | None = Query(default=None, max_length=64),
    ctx: AuthContext = Depends(get_current_auth),
    service: ToolExecutionService = Depends(get_tool_execution_service),
) -> ApiEnvelope[list[ToolDefinitionResponse]]:
    items = service.list_tools(ctx, category=category)
    return ApiEnvelope(data=[ToolDefinitionResponse(**item) for item in items])


@router.post(
    "/propose",
    response_model=ApiEnvelope[ToolProposeResponse],
    status_code=status.HTTP_200_OK,
    summary="Generate validated, non-executing tool call proposals from the configured ModelProvider",
)
def propose_tools_from_model(
    payload: ToolProposeRequest,
    ctx: AuthContext = Depends(
        require_any_permission("reconciliation:read", "exceptions:read", "documents:read")
    ),
    service: ToolExecutionService = Depends(get_tool_execution_service),
) -> ApiEnvelope[ToolProposeResponse]:
    res = service.propose_from_model(
        ctx,
        objective=payload.objective,
        context_text=payload.context_text,
        client_id=payload.client_id,
    )
    return ApiEnvelope(
        data=ToolProposeResponse(
            provider_name=res.provider_name,
            model_name=res.model_name,
            proposals=[
                ValidatedToolProposalResponse(
                    tool_name=p.tool.name,
                    tool_version=p.tool.version,
                    access_mode=p.access_mode,
                    requires_human_approval=p.requires_human_approval,
                    validated_arguments=p.validated_arguments,
                    rationale=p.rationale,
                )
                for p in res.proposals
            ],
            injection_signals=res.injection_signals,
            latency_ms=res.latency_ms,
        )
    )


@router.get(
    "/executions",
    response_model=PaginatedResponse[ToolExecutionRecordResponse],
    status_code=status.HTTP_200_OK,
    summary="List immutable tool execution audit records for the active firm",
)
def list_tool_executions(
    tool_name: str | None = Query(default=None, max_length=80),
    exec_status: str | None = Query(default=None, alias="status", max_length=32),
    pagination: PaginationParams = Depends(get_pagination_params),
    ctx: AuthContext = Depends(
        require_any_permission(
            "audit:read", "reconciliation:read", "exceptions:read", "documents:read"
        )
    ),
    service: ToolExecutionService = Depends(get_tool_execution_service),
) -> PaginatedResponse[ToolExecutionRecordResponse]:
    rows, total = service.list_executions(
        ctx,
        offset=pagination.offset,
        limit=pagination.limit,
        tool_name=tool_name,
        status=exec_status,
    )
    total_pages = (total + pagination.page_size - 1) // pagination.page_size if total else 0
    return PaginatedResponse(
        data=[ToolExecutionRecordResponse.model_validate(r) for r in rows],
        pagination=PageMeta(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
            total_pages=total_pages,
        ),
    )


@router.get(
    "/approvals",
    response_model=PaginatedResponse[ToolApprovalRequestResponse],
    status_code=status.HTTP_200_OK,
    summary="List human-in-the-loop tool approval requests for the active firm",
)
def list_tool_approvals(
    approval_status: str | None = Query(default=None, alias="status", max_length=24),
    pagination: PaginationParams = Depends(get_pagination_params),
    ctx: AuthContext = Depends(
        require_any_permission(
            "exceptions:read",
            "reconciliation:read",
            "exceptions:approve",
            "close:signoff",
        )
    ),
    service: ToolExecutionService = Depends(get_tool_execution_service),
) -> PaginatedResponse[ToolApprovalRequestResponse]:
    rows, total = service.list_approvals(
        ctx,
        offset=pagination.offset,
        limit=pagination.limit,
        status=approval_status,
    )
    total_pages = (total + pagination.page_size - 1) // pagination.page_size if total else 0
    return PaginatedResponse(
        data=[ToolApprovalRequestResponse.model_validate(r) for r in rows],
        pagination=PageMeta(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
            total_pages=total_pages,
        ),
    )


@router.post(
    "/approvals/{approval_id}/decide",
    response_model=ApiEnvelope[ToolApprovalDecisionResponse],
    status_code=status.HTTP_200_OK,
    summary="Approve or reject a pending tool execution request (Separation of Duties enforced)",
)
def decide_tool_approval(
    approval_id: uuid.UUID,
    payload: ToolApprovalDecisionRequest,
    ctx: AuthContext = Depends(get_current_auth),
    service: ToolExecutionService = Depends(get_tool_execution_service),
) -> ApiEnvelope[ToolApprovalDecisionResponse]:
    appr, outcome = service.decide_approval(
        ctx,
        approval_request_id=approval_id,
        decision=payload.decision,
        decision_notes=payload.decision_notes,
        execute_immediately=payload.execute_immediately,
    )
    return ApiEnvelope(
        data=ToolApprovalDecisionResponse(
            approval=ToolApprovalRequestResponse.model_validate(appr),
            execution=(
                ToolInvokeResponse(**outcome.__dict__) if outcome is not None else None
            ),
        )
    )


@router.post(
    "/{tool_name}/invoke",
    response_model=ApiEnvelope[ToolInvokeResponse],
    status_code=status.HTTP_200_OK,
    summary="Validate, authorize, and execute a governed financial tool (or queue HITL approval)",
)
def invoke_tool(
    tool_name: str,
    payload: ToolInvokeRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(get_current_auth),
    service: ToolExecutionService = Depends(get_tool_execution_service),
) -> ApiEnvelope[ToolInvokeResponse]:
    outcome = service.execute_tool(
        ctx,
        tool_name=tool_name,
        tool_version=payload.tool_version,
        arguments=payload.arguments,
        idempotency_key=idempotency_key,
        approval_request_id=payload.approval_request_id,
        proposal_source="api",
        rationale=payload.rationale,
    )
    if outcome.status == "pending_approval":
        response.status_code = status.HTTP_202_ACCEPTED
    return ApiEnvelope(
        data=ToolInvokeResponse(**outcome.__dict__),
        meta={"idempotent_replay": outcome.idempotent_replay},
    )
