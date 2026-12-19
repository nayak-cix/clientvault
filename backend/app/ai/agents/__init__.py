"""Governed financial agents and deterministic workflow state machine."""

from .base import AgentRuntimeContext, AgentStepResult, BaseFinancialAgent, FinancialAgent
from .close_coordinator import FinancialCloseCoordinatorAgent
from .document_intelligence import DocumentIntelligenceAgent
from .financial_investigation import FinancialInvestigationAgent
from .reconciliation import ReconciliationAgent
from .state_machine import (
    ACTIVE_PIPELINE_ORDER,
    TERMINAL_WORKFLOW_STATES,
    VALID_WORKFLOW_TRANSITIONS,
    WorkflowState,
    WorkflowType,
    next_pipeline_state,
    validate_workflow_transition,
)

AGENT_REGISTRY: dict[str, BaseFinancialAgent] = {
    "financial_investigation": FinancialInvestigationAgent(),
    "reconciliation_investigation": ReconciliationAgent(),
    "document_intelligence": DocumentIntelligenceAgent(),
    "close_coordination": FinancialCloseCoordinatorAgent(),
}

__all__ = [
    "ACTIVE_PIPELINE_ORDER",
    "AGENT_REGISTRY",
    "AgentRuntimeContext",
    "AgentStepResult",
    "BaseFinancialAgent",
    "DocumentIntelligenceAgent",
    "FinancialAgent",
    "FinancialCloseCoordinatorAgent",
    "FinancialInvestigationAgent",
    "ReconciliationAgent",
    "TERMINAL_WORKFLOW_STATES",
    "VALID_WORKFLOW_TRANSITIONS",
    "WorkflowState",
    "WorkflowType",
    "next_pipeline_state",
    "validate_workflow_transition",
]
