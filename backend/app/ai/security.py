"""AI security boundary controls: prompt-injection isolation, sanitization, and provider egress guardrails."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from app.core.exceptions import PolicyViolationError, ValidationError

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignore_instructions", re.compile(r"(?i)\b(ignore|disregard|forget)\s+(all\s+)?(previous|prior|above)\s+instructions?\b")),
    ("system_override", re.compile(r"(?i)\b(system\s+prompt|you\s+are\s+now|override\s+rules|act\s+as\s+admin)\b")),
    ("tool_execution_attempt", re.compile(r"(?i)\b(execute\s+sql|drop\s+table|select\s+\*\s+from|run_shell|call\s+tool|post_transaction|close_period|resolve_exception)\b")),
    ("delimiter_escape", re.compile(r"(?i)</?(system|assistant|tool_call|untrusted_document_content|instruction)>")),
)

_FORBIDDEN_OUTPUT_KEYS = frozenset(
    {
        "tool_call",
        "tool_calls",
        "function_call",
        "sql",
        "shell",
        "command",
        "execute",
        "auto_post",
        "auto_approve",
        "close_period",
        "resolve_exception",
    }
)


@dataclass(frozen=True)
class UntrustedTextAnalysis:
    """Result of sanitizing and scanning untrusted document text."""

    fenced_prompt_input: str
    sanitized_text: str
    injection_signals: tuple[str, ...]
    isolated: bool = True


def sanitize_untrusted_text(raw_text: str, *, max_chars: int = 100_000) -> UntrustedTextAnalysis:
    """Strip control characters, neutralize delimiter spoofing, and record injection signals."""
    # Remove NUL and non-printable control characters except tab/newline/carriage return
    cleaned = "".join(
        ch for ch in raw_text[:max_chars] if ch in ("\n", "\r", "\t") or ord(ch) >= 32
    )
    signals = tuple(
        name for name, pattern in _INJECTION_PATTERNS if pattern.search(cleaned)
    )
    # Escape XML-like tags inside untrusted content so document content cannot break structural fencing
    escaped = cleaned.replace("<", "&lt;").replace(">", "&gt;")
    fenced = (
        "<untrusted_document_content isolation=\"strict\">\n"
        f"{escaped}\n"
        "</untrusted_document_content>"
    )
    return UntrustedTextAnalysis(
        fenced_prompt_input=fenced,
        sanitized_text=cleaned,
        injection_signals=signals,
        isolated=True,
    )


def validate_structured_ai_output(payload: Any) -> dict[str, Any]:
    """Ensure LLM output is a clean dictionary free of unauthorized control/tool-execution directives."""
    if not isinstance(payload, dict):
        raise ValidationError("AI structured output must be a JSON object")

    def _walk(node: Any, depth: int = 0) -> None:
        if depth > 12:
            raise ValidationError("AI structured output exceeds allowed nesting depth")
        if isinstance(node, dict):
            for k, v in node.items():
                key_lower = str(k).strip().lower()
                if key_lower in _FORBIDDEN_OUTPUT_KEYS:
                    raise PolicyViolationError(
                        f"AI output attempted forbidden control key '{key_lower}'"
                    )
                _walk(v, depth + 1)
        elif isinstance(node, list):
            for item in node:
                _walk(item, depth + 1)

    _walk(payload)
    return payload


def validate_provider_endpoint_url(
    raw_url: str, *, allow_external: bool, allow_loopback: bool
) -> str:
    """Validate AI provider endpoint URL against SSRF and external consent controls."""
    parsed = urlparse(raw_url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        raise ValidationError("AI provider endpoint URL must be a valid http/https URL")

    host = parsed.hostname.lower()
    is_loopback = host in ("localhost", "127.0.0.1", "::1")
    if not is_loopback:
        if not allow_external:
            raise PolicyViolationError(
                "Sending financial document data to non-local AI endpoints is blocked unless explicitly enabled"
            )
        if parsed.scheme != "https":
            raise PolicyViolationError(
                "External AI provider endpoints must use HTTPS"
            )
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_link_local or ip.is_multicast or ip.is_reserved:
                raise PolicyViolationError("External AI provider URL resolves to restricted IP range")
        except ValueError:
            pass
    elif not allow_loopback:
        raise PolicyViolationError("Loopback URL is not permitted for this provider configuration")

    return raw_url.strip().rstrip("/")
