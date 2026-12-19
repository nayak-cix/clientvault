"""Firm-level external AI transmission consent and provider governance service."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.models_adapter import ModelProvider
from app.core.config import AppSettings
from app.core.exceptions import PolicyViolationError
from app.db.models.governance import SystemConfiguration
from app.db.session import tenant_session
from app.schemas.ai import FirmAiPolicyResponse, FirmAiPolicyUpdateRequest
from app.security.audit import AuditService
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService

logger = logging.getLogger("clientvault.ai.policy")

AI_POLICY_CONFIG_KEY = "ai_external_transmission_policy"


def _default_policy_dict() -> dict[str, Any]:
    return {
        "external_ai_enabled": False,
        "approved_provider": None,
        "approved_model": None,
        "data_minimization_enabled": True,
        "consent_notes": None,
        "authorized_by_membership_id": None,
        "authorized_at": None,
    }


def _describe_data_recipient(
    *, settings: AppSettings, model_provider: ModelProvider
) -> str | None:
    health = model_provider.health_check()
    if health.mode == "disabled":
        return None
    if health.mode == "local":
        return f"local:{model_provider.provider_name}"
    if model_provider.provider_name == "anthropic":
        return f"external:anthropic ({settings.anthropic_base_url})"
    if model_provider.provider_name == "openai_compatible":
        return f"external:openai_compatible ({settings.external_ai_base_url})"
    return f"external:{model_provider.provider_name}"


def get_firm_policy_record(session: Session, firm_id: uuid.UUID) -> dict[str, Any]:
    """Read firm-scoped external AI policy under active tenant_session() / FORCE RLS."""
    row = session.execute(
        select(SystemConfiguration).where(
            SystemConfiguration.firm_id == firm_id,
            SystemConfiguration.config_key == AI_POLICY_CONFIG_KEY,
        )
    ).scalar_one_or_none()
    merged = _default_policy_dict()
    if row is not None and isinstance(row.config_value, dict):
        merged.update(row.config_value)
    return merged


def assert_external_provider_authorized(
    session: Session,
    *,
    firm_id: uuid.UUID,
    settings: AppSettings,
    provider: Any,
) -> dict[str, Any]:
    """Enforce deployment + firm-level external transmission consent for any LLM or embedding provider."""
    policy = get_firm_policy_record(session, firm_id)
    health = provider.health_check()
    if health.mode != "external":
        return policy

    if not settings.ai_allow_external_provider:
        raise PolicyViolationError(
            "External AI data transmission is disabled at deployment level (CLIENTVAULT_AI_ALLOW_EXTERNAL_PROVIDER=false)"
        )

    if settings.ai_require_firm_consent:
        if not bool(policy.get("external_ai_enabled")):
            raise PolicyViolationError(
                "External AI data transmission is not authorized for this firm; explicit firm consent is required"
            )
        approved_provider = policy.get("approved_provider")
        if approved_provider and approved_provider != provider.provider_name:
            raise PolicyViolationError(
                f"Firm external AI policy approves '{approved_provider}', not '{provider.provider_name}'"
            )

    return policy


def assert_external_ai_authorized(
    session: Session,
    *,
    firm_id: uuid.UUID,
    settings: AppSettings,
    model_provider: ModelProvider,
) -> dict[str, Any]:
    """Enforce deployment + firm-level external AI transmission authorization before outbound calls."""
    return assert_external_provider_authorized(
        session,
        firm_id=firm_id,
        settings=settings,
        provider=model_provider,
    )


class AiPolicyService:
    """Manages per-firm external AI transmission authorization in system_configurations."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        settings: AppSettings,
        model_provider: ModelProvider,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._model = model_provider

    def _to_response(self, firm_id: uuid.UUID, policy: dict[str, Any]) -> FirmAiPolicyResponse:
        health = self._model.health_check()
        auth_mid = policy.get("authorized_by_membership_id")
        return FirmAiPolicyResponse(
            firm_id=firm_id,
            external_ai_enabled=bool(policy.get("external_ai_enabled", False)),
            approved_provider=policy.get("approved_provider"),
            approved_model=policy.get("approved_model"),
            data_minimization_enabled=bool(policy.get("data_minimization_enabled", True)),
            consent_notes=policy.get("consent_notes"),
            authorized_by_membership_id=uuid.UUID(str(auth_mid)) if auth_mid else None,
            authorized_at=policy.get("authorized_at"),
            deployment_external_ai_allowed=self._settings.ai_allow_external_provider,
            active_provider=health.provider_name,
            active_provider_mode=health.mode,
            active_data_recipient=_describe_data_recipient(
                settings=self._settings, model_provider=self._model
            ),
        )

    def get_policy(self, ctx: AuthContext) -> FirmAiPolicyResponse:
        AuthorizationService.authorize(ctx, required_permission="reconciliation:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            policy = get_firm_policy_record(ts, firm_id)
            return self._to_response(firm_id, policy)

    def update_policy(
        self, ctx: AuthContext, payload: FirmAiPolicyUpdateRequest
    ) -> FirmAiPolicyResponse:
        AuthorizationService.authorize_any(
            ctx, required_permissions=("users:manage", "retention:manage")
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        if payload.external_ai_enabled and not self._settings.ai_allow_external_provider:
            raise PolicyViolationError(
                "Cannot enable firm external AI transmission while deployment CLIENTVAULT_AI_ALLOW_EXTERNAL_PROVIDER=false"
            )

        with tenant_session(self._session_factory, firm_id) as ts:
            existing = ts.execute(
                select(SystemConfiguration).where(
                    SystemConfiguration.firm_id == firm_id,
                    SystemConfiguration.config_key == AI_POLICY_CONFIG_KEY,
                )
            ).scalar_one_or_none()
            prev_val = (
                dict(existing.config_value)
                if existing is not None and isinstance(existing.config_value, dict)
                else _default_policy_dict()
            )
            now_iso = datetime.now(timezone.utc).isoformat()
            new_val = {
                "external_ai_enabled": payload.external_ai_enabled,
                "approved_provider": payload.approved_provider,
                "approved_model": payload.approved_model,
                "data_minimization_enabled": payload.data_minimization_enabled,
                "consent_notes": payload.consent_notes,
                "authorized_by_membership_id": str(ctx.active_membership_id),
                "authorized_at": now_iso,
            }
            if existing is None:
                row = SystemConfiguration(
                    firm_id=firm_id,
                    config_key=AI_POLICY_CONFIG_KEY,
                    config_value=new_val,
                    is_secret=False,
                    updated_by_user_id=ctx.user_id,
                )
                ts.add(row)
            else:
                existing.config_value = new_val
                existing.updated_by_user_id = ctx.user_id
            ts.flush()

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "firm_admin",
                action="ai.external_transmission_policy.updated",
                entity_type="system_configuration",
                entity_id=firm_id,
                previous_state_ref=prev_val,
                new_state_ref=new_val,
            )
            logger.info(
                "Updated firm AI transmission policy (external_enabled=%s, approved_provider=%s)",
                payload.external_ai_enabled,
                payload.approved_provider,
            )
            return self._to_response(firm_id, new_val)
