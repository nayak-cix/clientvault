"""Strict separation between untrusted LLM tool proposals and validated, authorized execution requests."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from pydantic import ValidationError as PydanticValidationError

from app.core.exceptions import PolicyViolationError, ValidationError

from .registry import ToolDefinition, ToolRegistry

_FORBIDDEN_TOOL_NAMES = frozenset(
    {
        "sql",
        "execute_sql",
        "raw_sql",
        "shell",
        "bash",
        "exec",
        "execute",
        "eval",
        "python",
        "subprocess",
        "http_request",
        "auto_post",
        "auto_approve",
        "close_period",
        "resolve_exception",
    }
)

_FORBIDDEN_ARG_KEYS = frozenset(
    {
        "sql",
        "query_sql",
        "raw_sql",
        "shell",
        "command",
        "bash",
        "exec",
        "eval",
        "__class__",
        "__globals__",
        "__builtins__",
    }
)

_DANGEROUS_STRING_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "sql_injection_pattern",
        re.compile(r"(?i)(;\s*(drop|delete|truncate|alter|grant|revoke)\s+|union\s+all\s+select)"),
    ),
    (
        "shell_escape_pattern",
        re.compile(r"(\$\([^)]+\)|`[^`]+`|&&\s*(rm|curl|wget|sh|bash)\b)"),
    ),
)


class _RawLlmProposalEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_name: str = Field(min_length=1, max_length=80)
    tool_version: str | None = Field(default=None, max_length=32)
    arguments: dict[str, Any] = Field(default_factory=dict)
    rationale: str = Field(default="", max_length=2000)


@dataclass(frozen=True)
class ValidatedToolProposal:
    """Typed, schema-validated tool proposal ready for authorization & human-approval gating."""

    tool: ToolDefinition
    validated_arguments: dict[str, Any]
    rationale: str
    requires_human_approval: bool
    access_mode: str


def scan_arguments_for_injection(value: Any, *, depth: int = 0) -> None:
    """Reject forbidden control keys and dangerous SQL/shell injection payloads inside tool args."""
    if depth > 10:
        raise ValidationError("Tool arguments exceed maximum nesting depth")
    if isinstance(value, dict):
        for k, v in value.items():
            key_lower = str(k).strip().lower()
            if key_lower in _FORBIDDEN_ARG_KEYS:
                raise PolicyViolationError(
                    f"Tool proposal attempted forbidden argument key '{key_lower}'"
                )
            scan_arguments_for_injection(v, depth=depth + 1)
    elif isinstance(value, list):
        for item in value:
            scan_arguments_for_injection(item, depth=depth + 1)
    elif isinstance(value, str):
        for code, pattern in _DANGEROUS_STRING_PATTERNS:
            if pattern.search(value):
                raise PolicyViolationError(
                    f"Tool argument rejected due to unsafe pattern ({code})"
                )


def parse_untrusted_tool_proposals(
    raw_llm_payload: dict[str, Any],
    *,
    registry: ToolRegistry,
    max_proposals: int = 5,
) -> list[ValidatedToolProposal]:
    """Validate raw untrusted LLM JSON proposals strictly against allowlisted ToolRegistry contracts.

    Never executes tools directly and never permits arbitrary SQL, shell, or unregistered tools.
    """
    if not isinstance(raw_llm_payload, dict):
        raise ValidationError("LLM tool proposal payload must be a JSON object")

    raw_items = raw_llm_payload.get("proposed_tools")
    if raw_items is None:
        # Also tolerate single-proposal envelope shape
        if "tool_name" in raw_llm_payload:
            raw_items = [raw_llm_payload]
        else:
            return []

    if not isinstance(raw_items, list):
        raise ValidationError("'proposed_tools' must be a list")
    if len(raw_items) > max_proposals:
        raise ValidationError(f"At most {max_proposals} tool proposals allowed per turn")

    validated: list[ValidatedToolProposal] = []
    for raw_item in raw_items:
        try:
            env = _RawLlmProposalEnvelope.model_validate(raw_item)
        except PydanticValidationError as exc:
            raise ValidationError(
                "Malformed tool proposal structure",
                details=[{"error": str(exc)}],
            ) from exc

        tool_name_norm = env.tool_name.strip()
        if tool_name_norm.lower() in _FORBIDDEN_TOOL_NAMES:
            raise PolicyViolationError(
                f"Proposed tool '{tool_name_norm}' is explicitly forbidden"
            )
        if not registry.contains(tool_name_norm, env.tool_version):
            raise PolicyViolationError(
                f"Proposed tool '{tool_name_norm}' is not in the governed ToolRegistry"
            )

        tool = registry.get(tool_name_norm, env.tool_version)
        scan_arguments_for_injection(env.arguments)
        try:
            parsed_args = tool.input_schema.model_validate(env.arguments)
        except PydanticValidationError as exc:
            raise ValidationError(
                f"Invalid arguments proposed for tool '{tool.name}'",
                details=[{"error": str(exc)}],
            ) from exc

        validated.append(
            ValidatedToolProposal(
                tool=tool,
                validated_arguments=parsed_args.model_dump(mode="json"),
                rationale=env.rationale.strip(),
                requires_human_approval=tool.requires_human_approval,
                access_mode=tool.access_mode,
            )
        )
    return validated
