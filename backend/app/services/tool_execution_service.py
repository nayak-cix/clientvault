"""Controlled tool execution service enforcing RBAC, ABAC, HITL approvals, timeouts, retries, and immutable audit."""

from __future__ import annotations

import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.orm import Session, sessionmaker

from app.ai.embeddings import EmbeddingProvider
from app.ai.models_adapter import ModelProvider, invoke_tool_proposal_model
from app.ai.ocr import OcrProvider
from app.ai.security import sanitize_untrusted_text
from app.ai.storage import LocalFilesystemStorageAdapter
from app.ai.tools.handlers import assert_client_abac_access, build_default_tool_registry
from app.ai.tools.proposal import ValidatedToolProposal, parse_untrusted_tool_proposals
from app.ai.tools.registry import ToolDefinition, ToolExecutionContext, ToolRegistry
from app.ai.tools.schemas import (
    UpdateInvestigationStatusInput,
)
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
from app.db.models.tools import ToolApprovalRequest, ToolExecution
from app.db.session import tenant_session
from app.observability.metrics import ObservabilityRegistry
from app.repositories.idempotency import canonical_request_hash, validate_idempotency_key
from app.repositories.tools import ToolApprovalRepository, ToolExecutionRepository
from app.security.audit import AuditService
from app.services.ai_policy_service import assert_external_ai_authorized
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService

logger = logging.getLogger("clientvault.ai.tools")


@dataclass(frozen=True)
class ToolExecutionOutcome:
    execution_id: uuid.UUID
    tool_name: str
    tool_version: str
    access_mode: str
    status: str
    output: dict[str, Any]
    approval_request_id: uuid.UUID | None
    idempotent_replay: bool
    latency_ms: int
    attempt_count: int


@dataclass(frozen=True)
class ToolProposalResult:
    provider_name: str
    model_name: str
    proposals: list[ValidatedToolProposal]
    injection_signals: list[str]
    latency_ms: int


def _extract_client_id_arg(arguments: dict[str, Any]) -> uuid.UUID | None:
    raw = arguments.get("client_id")
    if raw is None:
        return None
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        return None


class ToolExecutionService:
    """Central execution boundary for governed, auditable financial tool calling."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        settings: AppSettings,
        storage_adapter: LocalFilesystemStorageAdapter,
        ocr_provider: OcrProvider,
        model_provider: ModelProvider,
        embedding_provider: EmbeddingProvider,
        job_dispatcher: Any,
        observability: ObservabilityRegistry | None = None,
        registry: ToolRegistry | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._storage = storage_adapter
        self._ocr = ocr_provider
        self._model = model_provider
        self._embedder = embedding_provider
        self._dispatcher = job_dispatcher
        self._observability = observability
        self._registry = registry or build_default_tool_registry()

    @property
    def registry(self) -> ToolRegistry:
        return self._registry

    def list_tools(
        self, ctx: AuthContext, *, category: str | None = None
    ) -> list[dict[str, Any]]:
        AuthorizationService.authorize(ctx)
        tools = self._registry.list_tools(category=category)
        return [
            {
                **t.to_contract_dict(),
                "actor_authorized": any(
                    p in ctx.permissions for p in t.required_permissions
                ),
            }
            for t in tools
        ]

    def _record_outcome(
        self,
        *,
        ctx: AuthContext,
        client_id: uuid.UUID | None,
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
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            row = ToolExecutionRepository(ts, firm_id).record_execution(
                client_id=client_id,
                actor_membership_id=ctx.active_membership_id,
                actor_user_id=ctx.user_id,
                tool_name=tool_name,
                tool_version=tool_version,
                access_mode=access_mode,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                approval_request_id=approval_request_id,
                proposal_source=proposal_source,
                input_summary=input_summary,
                output_summary=output_summary,
                status=status,
                error_code=error_code,
                error_detail=error_detail,
                latency_ms=latency_ms,
                attempt_count=attempt_count,
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action=f"tool.execution.{status}",
                entity_type="tool_execution",
                entity_id=row.id,
                new_state_ref={
                    "tool_name": tool_name,
                    "tool_version": tool_version,
                    "access_mode": access_mode,
                    "status": status,
                    "approval_request_id": (
                        str(approval_request_id) if approval_request_id else None
                    ),
                    "error_code": error_code,
                },
            )
            if self._observability is not None:
                trace_status = (
                    "rejected"
                    if status in ("rejected_auth", "rejected_validation")
                    else status
                )
                self._observability.record_trace(
                    firm_id=firm_id,
                    actor_membership_id=ctx.active_membership_id,
                    operation_type="tool_execution",
                    provider_name="tool_registry",
                    model_name=tool_name,
                    model_version=tool_version,
                    prompt_version=proposal_source,
                    tool_version=tool_version,
                    tool_execution_id=row.id,
                    latency_ms=latency_ms,
                    retry_count=max(0, attempt_count - 1),
                    status=trace_status,
                    error_category="tool_error" if error_code else None,
                    error_code=error_code,
                    metadata={
                        "tool_name": tool_name,
                        "access_mode": access_mode,
                        "proposal_source": proposal_source,
                        "approval_request_id": (
                            str(approval_request_id) if approval_request_id else None
                        ),
                    },
                    session=ts,
                )
            return row

    def _run_with_timeout_and_retry(
        self,
        tool: ToolDefinition,
        tctx: ToolExecutionContext,
        validated_input: Any,
    ) -> tuple[dict[str, Any], int]:
        attempts = 0
        max_tries = 1 + (tool.max_retries if tool.idempotent else 0)
        last_exc: Exception | None = None

        while attempts < max_tries:
            attempts += 1
            try:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    fut = pool.submit(tool.handler, tctx, validated_input)
                    result_model = fut.result(timeout=tool.timeout_seconds)
                out_validated = tool.output_schema.model_validate(
                    result_model.model_dump(mode="json")
                )
                return out_validated.model_dump(mode="json"), attempts
            except FuturesTimeoutError as exc:
                last_exc = ServiceUnavailableError(
                    f"Tool '{tool.name}' timed out after {tool.timeout_seconds}s"
                )
                if attempts >= max_tries:
                    raise TimeoutError(str(last_exc)) from exc
            except (
                AuthorizationError,
                PolicyViolationError,
                ValidationError,
                ConflictError,
                NotFoundError,
            ):
                raise
            except ServiceUnavailableError as exc:
                last_exc = exc
                if attempts >= max_tries:
                    raise
                time.sleep(min(1.0, 0.2 * attempts))
            except Exception:
                raise
        assert last_exc is not None
        raise last_exc

    def execute_tool(
        self,
        ctx: AuthContext,
        *,
        tool_name: str,
        arguments: dict[str, Any],
        tool_version: str | None = None,
        idempotency_key: str | None = None,
        approval_request_id: uuid.UUID | None = None,
        proposal_source: str = "api",
        rationale: str | None = None,
    ) -> ToolExecutionOutcome:
        AuthorizationService.authorize(ctx)
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None
        start = time.perf_counter()

        raw_req_hash = canonical_request_hash(
            {
                "tool_name": tool_name,
                "tool_version": tool_version or "latest",
                "arguments": arguments,
            }
        )
        raw_client_id = _extract_client_id_arg(arguments)

        # 1. Registry lookup (reject unregistered tools with immutable audit)
        try:
            tool = self._registry.get(tool_name, tool_version)
        except NotFoundError as exc:
            self._record_outcome(
                ctx=ctx,
                client_id=raw_client_id,
                tool_name=tool_name[:80],
                tool_version=tool_version or "unknown",
                access_mode="read_only",
                idempotency_key=None,
                request_hash=raw_req_hash,
                approval_request_id=None,
                proposal_source=proposal_source,
                input_summary=arguments,
                output_summary={},
                status="rejected_validation",
                error_code="unknown_tool",
                error_detail=exc.message,
            )
            raise

        # 2. RBAC authorization check (audit rejected_auth on failure)
        try:
            AuthorizationService.authorize_any(
                ctx, required_permissions=tool.required_permissions
            )
        except AuthorizationError as exc:
            self._record_outcome(
                ctx=ctx,
                client_id=raw_client_id,
                tool_name=tool.name,
                tool_version=tool.version,
                access_mode=tool.access_mode,
                idempotency_key=None,
                request_hash=raw_req_hash,
                approval_request_id=None,
                proposal_source=proposal_source,
                input_summary=arguments,
                output_summary={},
                status="rejected_auth",
                error_code="rbac_denied",
                error_detail=exc.message,
            )
            raise

        # 3. Strict Pydantic validation & injection scan
        from app.ai.tools.proposal import scan_arguments_for_injection

        try:
            scan_arguments_for_injection(arguments)
            parsed_input = tool.input_schema.model_validate(arguments)
        except (PydanticValidationError, ValidationError, PolicyViolationError) as exc:
            self._record_outcome(
                ctx=ctx,
                client_id=raw_client_id,
                tool_name=tool.name,
                tool_version=tool.version,
                access_mode=tool.access_mode,
                idempotency_key=None,
                request_hash=raw_req_hash,
                approval_request_id=None,
                proposal_source=proposal_source,
                input_summary=arguments,
                output_summary={},
                status="rejected_validation",
                error_code="argument_validation_failed",
                error_detail=str(exc),
            )
            if isinstance(exc, ClientVaultError):
                raise
            raise ValidationError(
                f"Invalid arguments for tool '{tool.name}'",
                details=[{"error": str(exc)}],
            ) from exc

        clean_args = parsed_input.model_dump(mode="json")
        client_id = _extract_client_id_arg(clean_args)
        req_hash = canonical_request_hash(
            {
                "tool_name": tool.name,
                "tool_version": tool.version,
                "arguments": clean_args,
            }
        )
        idem = (
            validate_idempotency_key(idempotency_key)
            if idempotency_key is not None
            else None
        )

        # 4. Idempotency replay check
        if idem is not None:
            with tenant_session(self._session_factory, firm_id) as ts:
                prev = ToolExecutionRepository(ts, firm_id).get_by_idempotency_key(
                    tool_name=tool.name, idempotency_key=idem
                )
                if prev is not None:
                    if prev.request_hash != req_hash:
                        raise ConflictError(
                            "Idempotency-Key already used with different tool arguments"
                        )
                    return ToolExecutionOutcome(
                        execution_id=prev.id,
                        tool_name=prev.tool_name,
                        tool_version=prev.tool_version,
                        access_mode=prev.access_mode,
                        status=prev.status,
                        output=dict(prev.output_summary or {}),
                        approval_request_id=prev.approval_request_id,
                        idempotent_replay=True,
                        latency_ms=prev.latency_ms,
                        attempt_count=prev.attempt_count,
                    )

        # 5. ABAC client-level check (when client_id is provided in arguments)
        if client_id is not None:
            try:
                with tenant_session(self._session_factory, firm_id) as ts:
                    assert_client_abac_access(
                        ts,
                        ctx=ctx,
                        firm_id=firm_id,
                        client_id=client_id,
                        settings=self._settings,
                        require_write=(tool.access_mode == "state_changing"),
                    )
            except AuthorizationError as exc:
                self._record_outcome(
                    ctx=ctx,
                    client_id=client_id,
                    tool_name=tool.name,
                    tool_version=tool.version,
                    access_mode=tool.access_mode,
                    idempotency_key=None,
                    request_hash=req_hash,
                    approval_request_id=None,
                    proposal_source=proposal_source,
                    input_summary=clean_args,
                    output_summary={},
                    status="rejected_auth",
                    error_code="abac_client_denied",
                    error_detail=exc.message,
                )
                raise

        # 6. Human-in-the-loop approval gate for sensitive state-changing tools
        if tool.requires_human_approval and approval_request_id is None:
            with tenant_session(self._session_factory, firm_id) as ts:
                appr = ToolApprovalRepository(ts, firm_id).create_request(
                    client_id=client_id,
                    requested_by_membership_id=ctx.active_membership_id,
                    tool_name=tool.name,
                    tool_version=tool.version,
                    action_payload=clean_args,
                    request_hash=req_hash,
                    rationale=rationale
                    or f"Human approval required prior to executing '{tool.name}'",
                    evidence_refs=[],
                )
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="tool.approval.requested",
                    entity_type="tool_approval_request",
                    entity_id=appr.id,
                    new_state_ref={
                        "tool_name": tool.name,
                        "tool_version": tool.version,
                        "request_hash": req_hash,
                    },
                )
                appr_id = appr.id

            exec_row = self._record_outcome(
                ctx=ctx,
                client_id=client_id,
                tool_name=tool.name,
                tool_version=tool.version,
                access_mode=tool.access_mode,
                idempotency_key=idem,
                request_hash=req_hash,
                approval_request_id=appr_id,
                proposal_source=proposal_source,
                input_summary=clean_args,
                output_summary={
                    "approval_required": True,
                    "approval_request_id": str(appr_id),
                    "status": "pending_approval",
                },
                status="pending_approval",
                latency_ms=max(0, int((time.perf_counter() - start) * 1000)),
            )
            return ToolExecutionOutcome(
                execution_id=exec_row.id,
                tool_name=tool.name,
                tool_version=tool.version,
                access_mode=tool.access_mode,
                status="pending_approval",
                output=dict(exec_row.output_summary),
                approval_request_id=appr_id,
                idempotent_replay=False,
                latency_ms=exec_row.latency_ms,
                attempt_count=1,
            )

        if approval_request_id is not None:
            with tenant_session(self._session_factory, firm_id) as ts:
                appr = ToolApprovalRepository(ts, firm_id).get_by_id(
                    approval_request_id, for_update=True
                )
                if appr is None:
                    raise NotFoundError("Tool approval request was not found")
                if appr.status != "approved":
                    raise ConflictError(
                        f"Approval request is in status '{appr.status}', expected 'approved'"
                    )
                if appr.tool_name != tool.name or appr.request_hash != req_hash:
                    raise ConflictError(
                        "Approval request tool_name or payload hash mismatch"
                    )
                if (
                    appr.decided_by_membership_id is None
                    or appr.decided_by_membership_id == appr.requested_by_membership_id
                ):
                    raise PolicyViolationError(
                        "Separation of duties violated on tool approval request"
                    )

        # 7. Execute tool handler with timeout & bounded retry
        tctx = ToolExecutionContext(
            auth=ctx,
            session_factory=self._session_factory,
            settings=self._settings,
            storage_adapter=self._storage,
            ocr_provider=self._ocr,
            model_provider=self._model,
            embedding_provider=self._embedder,
            job_dispatcher=self._dispatcher,
            observability=self._observability,
            registry=self._registry,
            client_id_resolved=client_id,
        )
        try:
            output_dict, attempts = self._run_with_timeout_and_retry(
                tool, tctx, parsed_input
            )
            elapsed_ms = max(0, int((time.perf_counter() - start) * 1000))
            exec_row = self._record_outcome(
                ctx=ctx,
                client_id=client_id,
                tool_name=tool.name,
                tool_version=tool.version,
                access_mode=tool.access_mode,
                idempotency_key=idem,
                request_hash=req_hash,
                approval_request_id=approval_request_id,
                proposal_source=proposal_source,
                input_summary=clean_args,
                output_summary=output_dict,
                status="succeeded",
                latency_ms=elapsed_ms,
                attempt_count=attempts,
            )
            if approval_request_id is not None:
                with tenant_session(self._session_factory, firm_id) as ts:
                    appr = ToolApprovalRepository(ts, firm_id).get_by_id(
                        approval_request_id, for_update=True
                    )
                    if appr is not None and appr.status == "approved":
                        appr.status = "executed"
                        appr.executed_at = datetime.now(timezone.utc)
                        appr.executed_tool_execution_id = exec_row.id
                        ts.flush()

            return ToolExecutionOutcome(
                execution_id=exec_row.id,
                tool_name=tool.name,
                tool_version=tool.version,
                access_mode=tool.access_mode,
                status="succeeded",
                output=output_dict,
                approval_request_id=approval_request_id,
                idempotent_replay=False,
                latency_ms=elapsed_ms,
                attempt_count=attempts,
            )
        except TimeoutError as exc:
            elapsed_ms = max(0, int((time.perf_counter() - start) * 1000))
            self._record_outcome(
                ctx=ctx,
                client_id=client_id,
                tool_name=tool.name,
                tool_version=tool.version,
                access_mode=tool.access_mode,
                idempotency_key=None,
                request_hash=req_hash,
                approval_request_id=approval_request_id,
                proposal_source=proposal_source,
                input_summary=clean_args,
                output_summary={},
                status="timed_out",
                error_code="execution_timeout",
                error_detail=str(exc),
                latency_ms=elapsed_ms,
            )
            raise ServiceUnavailableError(str(exc)) from exc
        except AuthorizationError as exc:
            elapsed_ms = max(0, int((time.perf_counter() - start) * 1000))
            self._record_outcome(
                ctx=ctx,
                client_id=client_id,
                tool_name=tool.name,
                tool_version=tool.version,
                access_mode=tool.access_mode,
                idempotency_key=None,
                request_hash=req_hash,
                approval_request_id=approval_request_id,
                proposal_source=proposal_source,
                input_summary=clean_args,
                output_summary={},
                status="rejected_auth",
                error_code="authorization_denied",
                error_detail=exc.message,
                latency_ms=elapsed_ms,
            )
            raise
        except Exception as exc:
            elapsed_ms = max(0, int((time.perf_counter() - start) * 1000))
            err_code = exc.code if isinstance(exc, ClientVaultError) else type(exc).__name__
            self._record_outcome(
                ctx=ctx,
                client_id=client_id,
                tool_name=tool.name,
                tool_version=tool.version,
                access_mode=tool.access_mode,
                idempotency_key=None,
                request_hash=req_hash,
                approval_request_id=approval_request_id,
                proposal_source=proposal_source,
                input_summary=clean_args,
                output_summary={},
                status="failed",
                error_code=err_code,
                error_detail=str(exc),
                latency_ms=elapsed_ms,
            )
            raise

    def _required_approval_permissions(
        self, tool: ToolDefinition, action_payload: dict[str, Any]
    ) -> tuple[str, ...]:
        if tool.name == "update_investigation_status":
            parsed = UpdateInvestigationStatusInput.model_validate(action_payload)
            if parsed.target_status in ("approved", "resolved", "dismissed"):
                return ("exceptions:approve",)
            if parsed.target_status == "reviewed":
                return ("exceptions:review", "exceptions:approve")
            return ("exceptions:investigate", "exceptions:review", "exceptions:approve")
        return tool.approval_permissions or tool.required_permissions

    def decide_approval(
        self,
        ctx: AuthContext,
        *,
        approval_request_id: uuid.UUID,
        decision: str,
        decision_notes: str | None = None,
        execute_immediately: bool = False,
    ) -> tuple[ToolApprovalRequest, ToolExecutionOutcome | None]:
        AuthorizationService.authorize(ctx)
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None
        if decision not in ("approved", "rejected"):
            raise ValidationError("decision must be 'approved' or 'rejected'")

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = ToolApprovalRepository(ts, firm_id)
            appr = repo.get_by_id(approval_request_id, for_update=True)
            if appr is None:
                raise NotFoundError("Tool approval request was not found")
            if appr.status != "pending":
                raise ConflictError(
                    f"Approval request is already '{appr.status}' and cannot be re-decided"
                )
            if appr.requested_by_membership_id == ctx.active_membership_id:
                raise PolicyViolationError(
                    "Separation of duties prohibits approving or rejecting your own request"
                )

            tool = self._registry.get(appr.tool_name, appr.tool_version)
            req_perms = self._required_approval_permissions(tool, appr.action_payload)
            AuthorizationService.authorize_any(ctx, required_permissions=req_perms)

            if appr.client_id is not None:
                assert_client_abac_access(
                    ts,
                    ctx=ctx,
                    firm_id=firm_id,
                    client_id=appr.client_id,
                    settings=self._settings,
                    require_write=True,
                )

            appr.status = decision
            appr.decided_by_membership_id = ctx.active_membership_id
            appr.decision_notes = decision_notes.strip() if decision_notes else None
            appr.decided_at = datetime.now(timezone.utc)
            appr.version += 1
            ts.flush()

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action=f"tool.approval.{decision}",
                entity_type="tool_approval_request",
                entity_id=appr.id,
                new_state_ref={
                    "tool_name": appr.tool_name,
                    "status": appr.status,
                    "version": appr.version,
                },
            )
            ts.refresh(appr)

        outcome: ToolExecutionOutcome | None = None
        if decision == "approved" and execute_immediately:
            outcome = self.execute_approved_request(
                ctx, approval_request_id=approval_request_id
            )
            with tenant_session(self._session_factory, firm_id) as ts:
                appr = ToolApprovalRepository(ts, firm_id).get_by_id(approval_request_id)
                assert appr is not None
        return appr, outcome

    def execute_approved_request(
        self, ctx: AuthContext, *, approval_request_id: uuid.UUID
    ) -> ToolExecutionOutcome:
        AuthorizationService.authorize(ctx)
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            appr = ToolApprovalRepository(ts, firm_id).get_by_id(approval_request_id)
            if appr is None:
                raise NotFoundError("Tool approval request was not found")
            if appr.status != "approved":
                raise ConflictError(
                    f"Approval request is in status '{appr.status}', expected 'approved'"
                )
            tool = self._registry.get(appr.tool_name, appr.tool_version)
            req_perms = self._required_approval_permissions(tool, appr.action_payload)
            AuthorizationService.authorize_any(ctx, required_permissions=req_perms)
            payload_copy = dict(appr.action_payload)
            tool_name = appr.tool_name
            tool_version = appr.tool_version

        return self.execute_tool(
            ctx,
            tool_name=tool_name,
            tool_version=tool_version,
            arguments=payload_copy,
            approval_request_id=approval_request_id,
            proposal_source="approval_execution",
        )

    def propose_from_model(
        self,
        ctx: AuthContext,
        *,
        objective: str,
        context_text: str = "",
        client_id: uuid.UUID | None = None,
    ) -> ToolProposalResult:
        """Invoke ModelProvider to generate untrusted tool proposals, then strictly validate & isolate them."""
        AuthorizationService.authorize_any(
            ctx,
            required_permissions=(
                "reconciliation:read",
                "exceptions:read",
                "documents:read",
            ),
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            assert_external_ai_authorized(
                ts,
                firm_id=firm_id,
                settings=self._settings,
                model_provider=self._model,
            )
            if client_id is not None:
                assert_client_abac_access(
                    ts,
                    ctx=ctx,
                    firm_id=firm_id,
                    client_id=client_id,
                    settings=self._settings,
                )

        allowed_specs = self._registry.export_llm_tool_specs(
            allowed_permissions=ctx.permissions
        )
        safe_obj = sanitize_untrusted_text(objective, max_chars=2000)
        safe_ctx = sanitize_untrusted_text(context_text, max_chars=12000)
        signals = sorted(
            set(safe_obj.injection_signals) | set(safe_ctx.injection_signals)
        )

        res = invoke_tool_proposal_model(
            model_provider=self._model,
            model_name=self._settings.ai_analysis_model,
            objective_fenced=safe_obj.fenced_prompt_input,
            context_fenced=safe_ctx.fenced_prompt_input,
            tool_specs=allowed_specs,
            timeout_seconds=self._settings.ai_request_timeout_seconds,
        )
        if self._observability is not None:
            self._observability.record_ai_usage(
                prompt_tokens=res.usage.prompt_tokens,
                completion_tokens=res.usage.completion_tokens,
                estimated_cost_usd=res.usage.estimated_cost_usd,
                success=True,
            )
        proposals = parse_untrusted_tool_proposals(
            res.parsed_json, registry=self._registry
        )
        return ToolProposalResult(
            provider_name=res.provider_name,
            model_name=res.model_name,
            proposals=proposals,
            injection_signals=signals,
            latency_ms=res.latency_ms,
        )

    def list_executions(
        self,
        ctx: AuthContext,
        *,
        offset: int = 0,
        limit: int = 25,
        tool_name: str | None = None,
        status: str | None = None,
    ) -> tuple[list[ToolExecution], int]:
        AuthorizationService.authorize_any(
            ctx,
            required_permissions=(
                "audit:read",
                "reconciliation:read",
                "exceptions:read",
                "documents:read",
            ),
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            return ToolExecutionRepository(ts, firm_id).list_paginated(
                offset=offset, limit=limit, tool_name=tool_name, status=status
            )

    def list_approvals(
        self,
        ctx: AuthContext,
        *,
        offset: int = 0,
        limit: int = 25,
        status: str | None = None,
    ) -> tuple[list[ToolApprovalRequest], int]:
        AuthorizationService.authorize_any(
            ctx,
            required_permissions=(
                "exceptions:read",
                "reconciliation:read",
                "exceptions:approve",
                "close:signoff",
            ),
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            return ToolApprovalRepository(ts, firm_id).list_paginated(
                offset=offset, limit=limit, status=status
            )
