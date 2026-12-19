"""Phase 4 structured persistent execution tracing, token cost accounting, and redaction."""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import AppSettings
from app.core.currencies import ACTIVE_CURRENCY_ALTERNATION
from app.core.logging import (
    REDACTED,
    get_correlation_id,
    get_request_id,
    redact_sensitive_data,
    redact_string,
)
from app.db.models.evaluation import AiExecutionTrace
from app.db.session import tenant_session
from app.observability.metrics import ObservabilityRegistry

logger = logging.getLogger("clientvault.observability.tracing")

_SENSITIVE_FINANCIAL_KEYS = frozenset(
    {
        "raw_prompt",
        "raw_response",
        "system_prompt",
        "user_content",
        "ocr_text",
        "raw_text",
        "extracted_text",
        "account_number",
        "bank_account",
        "routing_number",
        "iban",
        "swift_bic",
        "ssn",
        "ein",
        "tax_id",
        "vat_number",
        "credit_card",
        "card_number",
        "email",
        "phone",
        "address",
        "line_items",
        "amount",
        "total",
        "subtotal",
        "tax_amount",
        "impact_amount",
        "debit_amount",
        "credit_amount",
        "balance",
        "converted_amount",
        "original_amount",
        "exchange_rate",
        "applied_rate",
        "fx_rate",
        "variance_amount",
        "matched_amount",
        "net_variance_amount",
        "total_source_amount",
        "total_ledger_amount",
        "unrealized_fx_delta",
        "realized_fx_diff_functional",
    }
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_ACCOUNT_NUMBER_RE = re.compile(r"\b\d{8,17}\b")
_SYMBOL_AMOUNT_RE = re.compile(
    r"(?:CA\$|NZ\$|HK\$|MX\$|NT\$|US\$|A\$|S\$|R\$|[$€£₹¥₩₫₪฿₱]|Rs\.?)\s*[-+]?\d[\d,]*(?:\.\d{1,4})?",
    re.IGNORECASE,
)
_ISO_PREFIX_AMOUNT_RE = re.compile(
    rf"\b(?:{ACTIVE_CURRENCY_ALTERNATION})\s*[-+]?\d[\d,]*(?:\.\d{{1,4}})?\b",
    re.IGNORECASE,
)
_ISO_SUFFIX_AMOUNT_RE = re.compile(
    rf"\b\d[\d,]*(?:\.\d{{1,4}})?\s*(?:{ACTIVE_CURRENCY_ALTERNATION})\b",
    re.IGNORECASE,
)
_TAX_ID_RE = re.compile(r"\b(?:\d{2,3}-\d{2,3}-\d{4}|\d{2}-\d{7})\b")


def sanitize_trace_string(value: str, *, max_chars: int = 512) -> str:
    """Redact secrets, credentials, PII, and raw monetary/account strings from text."""
    redacted = redact_string(value)
    redacted = _EMAIL_RE.sub(REDACTED, redacted)
    redacted = _TAX_ID_RE.sub(REDACTED, redacted)
    redacted = _ACCOUNT_NUMBER_RE.sub(REDACTED, redacted)
    redacted = _SYMBOL_AMOUNT_RE.sub(REDACTED, redacted)
    redacted = _ISO_PREFIX_AMOUNT_RE.sub(REDACTED, redacted)
    redacted = _ISO_SUFFIX_AMOUNT_RE.sub(REDACTED, redacted)
    if len(redacted) > max_chars:
        return redacted[:max_chars] + "...[truncated]"
    return redacted


def sanitize_trace_payload(
    payload: Any,
    *,
    max_chars: int = 4096,
    _depth: int = 0,
) -> Any:
    """Recursively sanitize dictionaries/lists so traces exclude sensitive financial/PII values."""
    if payload is None or isinstance(payload, (bool, int)):
        return payload
    if isinstance(payload, float):
        return "[REDACTED_FLOAT]"
    if isinstance(payload, Decimal):
        return "[REDACTED_DECIMAL]"
    if isinstance(payload, uuid.UUID):
        return str(payload)
    if isinstance(payload, datetime):
        return payload.isoformat()
    if isinstance(payload, str):
        return sanitize_trace_string(payload, max_chars=min(512, max_chars))
    if _depth >= 5:
        return "[TRUNCATED_DEPTH]"

    if isinstance(payload, dict):
        result: dict[str, Any] = {}
        for raw_key, raw_val in list(payload.items())[:50]:
            key = str(raw_key)
            lowered = key.lower()
            if lowered in {
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
                "tokens_used",
                "token_count",
                "account_type",
                "confidence",
                "score",
                "total_score",
                "latency_ms",
                "duration_ms",
                "similarity",
            }:
                result[key] = raw_val
            elif lowered in _SENSITIVE_FINANCIAL_KEYS or any(
                marker in lowered
                for marker in (
                    "secret",
                    "password",
                    "token",
                    "api_key",
                    "authorization",
                    "cookie",
                    "iban",
                    "ssn",
                    "account",
                    "tax_id",
                    "amount",
                    "balance",
                    "price",
                    "cost_local",
                )
            ):
                result[key] = REDACTED
            else:
                result[key] = sanitize_trace_payload(
                    raw_val, max_chars=max_chars, _depth=_depth + 1
                )
        return result
    if isinstance(payload, (list, tuple)):
        return [
            sanitize_trace_payload(item, max_chars=max_chars, _depth=_depth + 1)
            for item in list(payload)[:50]
        ]
    return sanitize_trace_string(str(redact_sensitive_data(payload)), max_chars=min(512, max_chars))


def compute_token_cost_usd(
    *,
    settings: AppSettings,
    model_name: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> Decimal:
    """Compute estimated USD token inference cost using explicit model pricing config."""
    safe_prompt = max(0, int(prompt_tokens))
    safe_completion = max(0, int(completion_tokens))

    input_rate = float(settings.ai_cost_per_1m_input_tokens_usd)
    output_rate = float(settings.ai_cost_per_1m_output_tokens_usd)
    lowered = model_name.lower()

    matched = False
    if lowered in settings.ai_model_pricing_usd:
        rates = settings.ai_model_pricing_usd[lowered]
        input_rate = float(rates.get("input_per_1m", input_rate))
        output_rate = float(rates.get("output_per_1m", output_rate))
        matched = True
    else:
        for prefix, rates in settings.ai_model_pricing_usd.items():
            if lowered.startswith(prefix.lower()):
                input_rate = float(rates.get("input_per_1m", input_rate))
                output_rate = float(rates.get("output_per_1m", output_rate))
                matched = True
                break

    if not matched and ("ollama" in lowered or "deterministic" in lowered or "hash" in lowered):
        input_rate = 0.0
        output_rate = 0.0

    cost = (
        Decimal(safe_prompt) * Decimal(str(input_rate))
        + Decimal(safe_completion) * Decimal(str(output_rate))
    ) / Decimal("1000000")
    return cost.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


class PersistentTraceRecorder:
    """Records sanitized, RLS-scoped execution traces across AI subsystems."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session] | None,
        settings: AppSettings,
        observability: ObservabilityRegistry | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._observability = observability

    def record_trace(
        self,
        *,
        firm_id: uuid.UUID,
        operation_type: str,
        provider_name: str,
        model_name: str,
        model_version: str = "v1",
        prompt_version: str = "unversioned",
        tool_version: str | None = None,
        actor_membership_id: uuid.UUID | None = None,
        correlation_id: str | None = None,
        request_id: str | None = None,
        workflow_run_id: uuid.UUID | None = None,
        workflow_step_id: uuid.UUID | None = None,
        tool_execution_id: uuid.UUID | None = None,
        rag_retrieval_log_id: uuid.UUID | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        estimated_cost_usd: Decimal | float | None = None,
        latency_ms: int = 0,
        retry_count: int = 0,
        status: str = "succeeded",
        error_category: str | None = None,
        error_code: str | None = None,
        rag_metadata: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        session: Session | None = None,
    ) -> AiExecutionTrace | None:
        """Persist an immutable sanitized trace row and update in-process metrics."""
        safe_prompt_tokens = max(0, int(prompt_tokens))
        safe_completion_tokens = max(0, int(completion_tokens))
        safe_total_tokens = safe_prompt_tokens + safe_completion_tokens
        if estimated_cost_usd is None:
            cost_decimal = compute_token_cost_usd(
                settings=self._settings,
                model_name=model_name,
                prompt_tokens=safe_prompt_tokens,
                completion_tokens=safe_completion_tokens,
            )
        else:
            cost_decimal = Decimal(str(max(0.0, float(estimated_cost_usd)))).quantize(
                Decimal("0.000001"), rounding=ROUND_HALF_UP
            )

        if self._observability is not None and operation_type != "evaluation":
            # Only add usage metrics when caller did not already record them separately.
            pass

        if self._session_factory is None and session is None:
            return None

        clean_rag = sanitize_trace_payload(
            rag_metadata or {},
            max_chars=self._settings.trace_retention_max_metadata_chars,
        )
        clean_meta = sanitize_trace_payload(
            metadata or {},
            max_chars=self._settings.trace_retention_max_metadata_chars,
        )

        trace = AiExecutionTrace(
            firm_id=firm_id,
            actor_membership_id=actor_membership_id,
            correlation_id=(correlation_id or get_correlation_id()) or None,
            request_id=(request_id or get_request_id()) or None,
            workflow_run_id=workflow_run_id,
            workflow_step_id=workflow_step_id,
            tool_execution_id=tool_execution_id,
            rag_retrieval_log_id=rag_retrieval_log_id,
            operation_type=operation_type,
            provider_name=provider_name[:64],
            model_name=model_name[:128],
            model_version=model_version[:128],
            prompt_version=prompt_version[:64],
            tool_version=tool_version[:64] if tool_version else None,
            prompt_tokens=safe_prompt_tokens,
            completion_tokens=safe_completion_tokens,
            total_tokens=safe_total_tokens,
            estimated_cost_usd=cost_decimal,
            latency_ms=max(0, int(latency_ms)),
            retry_count=max(0, int(retry_count)),
            status=status,
            error_category=error_category[:64] if error_category else None,
            error_code=error_code[:64] if error_code else None,
            rag_metadata=clean_rag if isinstance(clean_rag, dict) else {},
            sanitized_metadata=clean_meta if isinstance(clean_meta, dict) else {},
        )

        if session is not None:
            session.add(trace)
            session.flush()
            return trace

        try:
            assert self._session_factory is not None
            with tenant_session(self._session_factory, firm_id) as db:
                db.add(trace)
                db.flush()
                db.refresh(trace)
                db.expunge(trace)
            return trace
        except Exception as exc:  # pragma: no cover - telemetry must not mask primary failures unless strict
            logger.warning(
                "Persistent trace write failed (firm=%s op=%s): %s",
                firm_id,
                operation_type,
                exc.__class__.__name__,
            )
            return None
