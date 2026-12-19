"""Explicit deterministic workflow state machine definitions and transition guards."""

from __future__ import annotations

from typing import Literal

from app.core.exceptions import ConflictError

WorkflowType = Literal[
    "financial_investigation",
    "reconciliation_investigation",
    "document_intelligence",
    "close_coordination",
]

WorkflowState = Literal[
    "queued",
    "gathering_evidence",
    "retrieving_knowledge",
    "analyzing",
    "recommending",
    "awaiting_approval",
    "executing_approved_action",
    "paused",
    "completed",
    "failed",
    "cancelled",
]

TERMINAL_WORKFLOW_STATES: frozenset[str] = frozenset(
    {"completed", "failed", "cancelled"}
)

ACTIVE_PIPELINE_ORDER: tuple[str, ...] = (
    "gathering_evidence",
    "retrieving_knowledge",
    "analyzing",
    "recommending",
)

VALID_WORKFLOW_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"gathering_evidence", "paused", "cancelled", "failed"}),
    "gathering_evidence": frozenset({"retrieving_knowledge", "paused", "cancelled", "failed"}),
    "retrieving_knowledge": frozenset({"analyzing", "paused", "cancelled", "failed"}),
    "analyzing": frozenset({"recommending", "paused", "cancelled", "failed"}),
    "recommending": frozenset({"awaiting_approval", "completed", "paused", "cancelled", "failed"}),
    "awaiting_approval": frozenset({"executing_approved_action", "paused", "cancelled", "failed"}),
    "executing_approved_action": frozenset({"completed", "awaiting_approval", "paused", "cancelled", "failed"}),
    "paused": frozenset(
        {
            "queued",
            "gathering_evidence",
            "retrieving_knowledge",
            "analyzing",
            "recommending",
            "awaiting_approval",
            "executing_approved_action",
            "cancelled",
            "failed",
        }
    ),
    "completed": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
}


def validate_workflow_transition(from_state: str, to_state: str) -> None:
    """Enforce deterministic state-machine transitions; raise ConflictError on invalid transition."""
    allowed = VALID_WORKFLOW_TRANSITIONS.get(from_state)
    if allowed is None:
        raise ConflictError(f"Unknown workflow state '{from_state}'")
    if to_state not in allowed:
        raise ConflictError(
            f"Invalid workflow state transition '{from_state}' -> '{to_state}'"
        )


def next_pipeline_state(current_state: str) -> str:
    """Return the next deterministic pipeline stage from queued or active pipeline states."""
    if current_state == "queued":
        return "gathering_evidence"
    idx = ACTIVE_PIPELINE_ORDER.index(current_state)
    if idx + 1 < len(ACTIVE_PIPELINE_ORDER):
        return ACTIVE_PIPELINE_ORDER[idx + 1]
    return "completed"
