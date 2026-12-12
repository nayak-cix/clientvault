"""Structured logging with correlation context and sensitive-data redaction."""

from __future__ import annotations

import json
import logging
import re
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

_request_id_ctx: ContextVar[str | None] = ContextVar("cv_request_id", default=None)
_correlation_id_ctx: ContextVar[str | None] = ContextVar("cv_correlation_id", default=None)
_firm_id_ctx: ContextVar[str | None] = ContextVar("cv_firm_id", default=None)

REDACTED = "[REDACTED]"

_SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "api_key",
    "apikey",
    "cookie",
    "credential",
    "private_key",
    "database_url",
    "redis_url",
    "dsn",
    "connection_string",
)

_URL_CREDS_RE = re.compile(
    r"((?:postgresql(?:\+psycopg)?|postgres|rediss?|https?)://)([^:/@\s]+):([^@\s]+)@",
    re.IGNORECASE,
)
_REDIS_AUTH_RE = re.compile(r"(rediss?://):([^@\s]+)@", re.IGNORECASE)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_KV_SECRET_RE = re.compile(
    r"(?i)\b(password|passwd|secret|token|api_key|apikey|authorization)\s*[:=]\s*(['\"]?)([^\s,'\";]+)\2"
)

_STANDARD_LOG_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)


def set_log_context(
    *,
    request_id: str | None = None,
    correlation_id: str | None = None,
    firm_id: str | None = None,
) -> tuple[Any, Any, Any]:
    """Bind request, correlation, and optional tenant ID into async/thread context."""
    t_req = _request_id_ctx.set(request_id)
    t_corr = _correlation_id_ctx.set(correlation_id)
    t_firm = _firm_id_ctx.set(firm_id)
    return t_req, t_corr, t_firm


def reset_log_context(tokens: tuple[Any, Any, Any]) -> None:
    """Restore previous logging context variables."""
    t_req, t_corr, t_firm = tokens
    _request_id_ctx.reset(t_req)
    _correlation_id_ctx.reset(t_corr)
    _firm_id_ctx.reset(t_firm)


def get_request_id() -> str | None:
    return _request_id_ctx.get()


def get_correlation_id() -> str | None:
    return _correlation_id_ctx.get()


def redact_string(value: str) -> str:
    """Scrub URL passwords, bearer tokens, and inline secret assignments from text."""
    scrubbed = _URL_CREDS_RE.sub(r"\1***:***@", value)
    scrubbed = _REDIS_AUTH_RE.sub(r"\1:***@?", scrubbed).replace(":***@?", ":***@")
    scrubbed = _BEARER_RE.sub(rf"\1{REDACTED}", scrubbed)
    scrubbed = _KV_SECRET_RE.sub(rf"\1={REDACTED}", scrubbed)
    return scrubbed


def redact_sensitive_data(value: Any, *, key_hint: str | None = None) -> Any:
    """Recursively redact sensitive keys and credential patterns from structured payloads."""
    if key_hint is not None:
        lowered = key_hint.lower()
        if any(part in lowered for part in _SENSITIVE_KEY_PARTS):
            return REDACTED

    if isinstance(value, dict):
        return {
            str(k): redact_sensitive_data(v, key_hint=str(k))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_sensitive_data(item) for item in value]
    if isinstance(value, str):
        return redact_string(value)
    return value


class SensitiveDataFilter(logging.Filter):
    """Logging filter that injects request/correlation IDs and scrubs secrets."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = _request_id_ctx.get()
        record.correlation_id = _correlation_id_ctx.get()
        record.firm_id = _firm_id_ctx.get()

        if isinstance(record.msg, str):
            record.msg = redact_string(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = redact_sensitive_data(record.args)
            elif isinstance(record.args, tuple):
                record.args = tuple(redact_sensitive_data(arg) for arg in record.args)

        for key in list(record.__dict__.keys()):
            if key not in _STANDARD_LOG_ATTRS and key not in (
                "request_id",
                "correlation_id",
                "firm_id",
            ):
                record.__dict__[key] = redact_sensitive_data(
                    record.__dict__[key], key_hint=key
                )
        return True


class JsonLogFormatter(logging.Formatter):
    """Formats log records as single-line UTC JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
            "correlation_id": getattr(record, "correlation_id", None),
            "firm_id": getattr(record, "firm_id", None),
        }
        extras = {
            k: v
            for k, v in record.__dict__.items()
            if k not in _STANDARD_LOG_ATTRS
            and k not in ("request_id", "correlation_id", "firm_id")
        }
        if extras:
            payload["context"] = redact_sensitive_data(extras)
        if record.exc_info:
            payload["exception"] = redact_string(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


class TextLogFormatter(logging.Formatter):
    """Human-readable UTC formatter for local development."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        req = getattr(record, "request_id", None) or "-"
        corr = getattr(record, "correlation_id", None) or "-"
        base = f"{ts} {record.levelname:<8} [{record.name}] req={req} corr={corr} {record.getMessage()}"
        if record.exc_info:
            base += "\n" + redact_string(self.formatException(record.exc_info))
        return base


def configure_logging(*, level: str = "INFO", log_format: str = "json") -> None:
    """Configure application logging with redaction filter and chosen formatter."""
    formatter: logging.Formatter = (
        JsonLogFormatter() if log_format == "json" else TextLogFormatter()
    )
    handler = logging.StreamHandler()
    handler.setFormatter(formatter)
    handler.addFilter(SensitiveDataFilter())

    root_logger = logging.getLogger("clientvault")
    root_logger.handlers.clear()
    root_logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    root_logger.addHandler(handler)
    root_logger.propagate = False
