"""Versioned, centrally governed Tool Registry with strict schemas and authorization contracts."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

from pydantic import BaseModel

from app.core.config import AppSettings
from app.core.exceptions import NotFoundError, ValidationError
from app.observability.metrics import ObservabilityRegistry
from app.services.auth_service import AuthContext

ToolAccessMode = Literal["read_only", "state_changing"]
ToolCategory = Literal[
    "financial_data",
    "reconciliation",
    "document_intelligence",
    "exception_management",
    "workflow",
    "knowledge_retrieval",
]


@dataclass(frozen=True)
class ToolExecutionContext:
    """Runtime dependencies propagated safely to authorized tool handlers."""

    auth: AuthContext
    session_factory: Any
    settings: AppSettings
    storage_adapter: Any
    ocr_provider: Any
    model_provider: Any
    embedding_provider: Any
    job_dispatcher: Any
    observability: ObservabilityRegistry | None
    registry: ToolRegistry
    client_id_resolved: uuid.UUID | None = None


ToolHandler = Callable[[ToolExecutionContext, BaseModel], BaseModel]


@dataclass(frozen=True)
class ToolDefinition:
    """Versioned contract defining schema, RBAC permissions, approval gate, and resilience policy."""

    name: str
    version: str
    category: ToolCategory
    description: str
    access_mode: ToolAccessMode
    requires_human_approval: bool
    required_permissions: tuple[str, ...]
    approval_permissions: tuple[str, ...]
    input_schema: type[BaseModel]
    output_schema: type[BaseModel]
    handler: ToolHandler
    timeout_seconds: float = 15.0
    max_retries: int = 1
    idempotent: bool = True
    tags: tuple[str, ...] = field(default_factory=tuple)

    def to_contract_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "category": self.category,
            "description": self.description,
            "access_mode": self.access_mode,
            "requires_human_approval": self.requires_human_approval,
            "required_permissions": list(self.required_permissions),
            "approval_permissions": list(self.approval_permissions),
            "timeout_seconds": self.timeout_seconds,
            "max_retries": self.max_retries,
            "idempotent": self.idempotent,
            "input_json_schema": self.input_schema.model_json_schema(),
            "output_json_schema": self.output_schema.model_json_schema(),
        }


class ToolRegistry:
    """Central allowlisted registry of versioned financial tools."""

    def __init__(self) -> None:
        self._versions: dict[tuple[str, str], ToolDefinition] = {}
        self._latest: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        if not tool.name or not tool.version:
            raise ValidationError("Tool name and version are required")
        key = (tool.name, tool.version)
        if key in self._versions:
            raise ValidationError(
                f"Duplicate tool registration for '{tool.name}' version '{tool.version}'"
            )
        if not tool.required_permissions:
            raise ValidationError(
                f"Tool '{tool.name}' must declare at least one required RBAC permission"
            )
        if tool.requires_human_approval and tool.access_mode != "state_changing":
            raise ValidationError(
                f"Tool '{tool.name}' cannot require human approval while marked read_only"
            )
        self._versions[key] = tool
        self._latest[tool.name] = tool

    def get(self, name: str, version: str | None = None) -> ToolDefinition:
        if version is not None:
            tool = self._versions.get((name, version))
            if tool is None:
                raise NotFoundError(
                    f"Tool '{name}' version '{version}' is not registered"
                )
            return tool
        tool = self._latest.get(name)
        if tool is None:
            raise NotFoundError(f"Tool '{name}' is not registered")
        return tool

    def contains(self, name: str, version: str | None = None) -> bool:
        if version is not None:
            return (name, version) in self._versions
        return name in self._latest

    def list_tools(self, *, category: str | None = None) -> list[ToolDefinition]:
        items = list(self._latest.values())
        if category is not None:
            items = [t for t in items if t.category == category]
        return sorted(items, key=lambda t: (t.category, t.name))

    def export_llm_tool_specs(
        self, *, allowed_permissions: frozenset[str] | None = None
    ) -> list[dict[str, Any]]:
        """Export strict tool definitions for LLM prompting, filtered by actor permissions if given."""
        specs: list[dict[str, Any]] = []
        for tool in self.list_tools():
            if allowed_permissions is not None and not any(
                p in allowed_permissions for p in tool.required_permissions
            ):
                continue
            specs.append(
                {
                    "name": tool.name,
                    "version": tool.version,
                    "category": tool.category,
                    "access_mode": tool.access_mode,
                    "requires_human_approval": tool.requires_human_approval,
                    "description": tool.description,
                    "parameters": tool.input_schema.model_json_schema(),
                }
            )
        return specs
