"""Base agent contract enforcing exclusive Phase 2 ToolExecutionService invocation and evidence separation."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from sqlalchemy.orm import Session, sessionmaker

from app.ai.models_adapter import ModelProvider, minimize_prompt_content
from app.ai.security import sanitize_untrusted_text
from app.core.config import AppSettings
from app.db.session import tenant_session
from app.observability.metrics import ObservabilityRegistry
from app.services.ai_policy_service import assert_external_ai_authorized
from app.services.auth_service import AuthContext
from app.services.tool_execution_service import ToolExecutionOutcome, ToolExecutionService


@dataclass(frozen=True)
class AgentRuntimeContext:
    """Execution context passed to agents — contains ToolExecutionService, never raw domain services."""

    auth: AuthContext
    session_factory: sessionmaker[Session]
    settings: AppSettings
    tool_service: ToolExecutionService
    model_provider: ModelProvider
    observability: ObservabilityRegistry | None = None
    workflow_run_id: uuid.UUID | None = None
    client_id: uuid.UUID | None = None
    period_id: uuid.UUID | None = None
    exception_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    reconciliation_run_id: uuid.UUID | None = None
    input_parameters: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentStepResult:
    """Structured output returned by an agent stage before deterministic checkpoint persistence."""

    agent_name: str
    stage: str
    tool_execution_ids: list[str] = field(default_factory=list)
    evidence_updates: dict[str, Any] = field(default_factory=dict)
    citations: list[dict[str, Any]] = field(default_factory=list)
    verified_facts: list[str] = field(default_factory=list)
    model_hypotheses: list[dict[str, Any]] = field(default_factory=list)
    recommendations: list[dict[str, Any]] = field(default_factory=list)
    injection_signals: list[str] = field(default_factory=list)
    pending_approval_request_id: uuid.UUID | None = None
    model_provider: str | None = None
    model_name: str | None = None
    prompt_version: str | None = None
    token_usage: dict[str, Any] = field(default_factory=dict)
    output_summary: dict[str, Any] = field(default_factory=dict)


class FinancialAgent(Protocol):
    agent_name: str
    workflow_type: str
    prompt_version: str

    def run_stage(
        self,
        rctx: AgentRuntimeContext,
        *,
        stage: str,
        evidence_bundle: dict[str, Any],
    ) -> AgentStepResult: ...


class BaseFinancialAgent:
    """Shared helper enforcing tool-only access, untrusted fencing, and fact/hypothesis separation."""

    agent_name: str = "base_agent"
    workflow_type: str = "financial_investigation"
    prompt_version: str = "p3-agent-v1"

    def invoke_tool(
        self,
        rctx: AgentRuntimeContext,
        *,
        tool_name: str,
        arguments: dict[str, Any],
        idempotency_key: str | None = None,
        rationale: str | None = None,
    ) -> ToolExecutionOutcome:
        return rctx.tool_service.execute_tool(
            rctx.auth,
            tool_name=tool_name,
            arguments=arguments,
            idempotency_key=idempotency_key,
            proposal_source="agent_workflow",
            rationale=rationale,
        )

    def synthesize_advisory_hypotheses(
        self,
        rctx: AgentRuntimeContext,
        *,
        task: str,
        system_instruction: str,
        untrusted_context_text: str,
    ) -> tuple[list[dict[str, Any]], list[str], dict[str, Any], str | None, str | None]:
        """Optional ModelProvider synthesis strictly isolated from tools and control paths."""
        sec = sanitize_untrusted_text(untrusted_context_text, max_chars=24_000)
        signals = list(sec.injection_signals)

        if rctx.model_provider.provider_name == "disabled":
            return [], signals, {}, None, None
        health = rctx.model_provider.health_check()
        if not health.available:
            return [], signals, {}, None, None

        firm_id = rctx.auth.active_firm_id
        assert firm_id is not None
        with tenant_session(rctx.session_factory, firm_id) as ts:
            assert_external_ai_authorized(
                ts,
                firm_id=firm_id,
                settings=rctx.settings,
                model_provider=rctx.model_provider,
            )

        minimized = minimize_prompt_content(
            sec.fenced_prompt_input, max_chars=rctx.settings.ai_max_input_chars
        )
        res = rctx.model_provider.generate_structured_json(
            task=task,
            model_name=rctx.settings.ai_analysis_model,
            system_prompt=(
                f"{system_instruction} "
                "Return JSON strictly with keys 'hypotheses' (list of objects with "
                "'title', 'rationale', 'confidence_basis') and 'summary' (string). "
                "Never emit SQL, shell commands, or tool execution keys."
            ),
            user_content=minimized,
            timeout_seconds=rctx.settings.ai_request_timeout_seconds,
        )
        if rctx.observability is not None:
            rctx.observability.record_ai_usage(
                prompt_tokens=res.usage.prompt_tokens,
                completion_tokens=res.usage.completion_tokens,
                estimated_cost_usd=res.usage.estimated_cost_usd,
                success=True,
            )
        raw_hyps = (res.parsed_json or {}).get("hypotheses") or []
        hyps: list[dict[str, Any]] = []
        if isinstance(raw_hyps, list):
            for item in raw_hyps[:5]:
                if isinstance(item, dict):
                    hyps.append(
                        {
                            "advisory_only": True,
                            "title": str(item.get("title") or "Advisory hypothesis")[:200],
                            "rationale": str(item.get("rationale") or "")[:1000],
                            "confidence_basis": str(item.get("confidence_basis") or "model_synthesis")[:200],
                        }
                    )
        token_usage = {
            "prompt_tokens": res.usage.prompt_tokens,
            "completion_tokens": res.usage.completion_tokens,
            "total_tokens": res.usage.total_tokens,
            "estimated_cost_usd": res.usage.estimated_cost_usd,
            "latency_ms": res.latency_ms,
        }
        return hyps, signals, token_usage, res.provider_name, res.model_name
