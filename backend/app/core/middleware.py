"""Security, correlation-ID, and payload-size enforcement ASGI middleware."""

from __future__ import annotations

import logging
import re
import time
import uuid
from typing import Callable

from fastapi import status
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .exceptions import build_error_payload
from .logging import reset_log_context, set_log_context

logger = logging.getLogger("clientvault.http")

_SAFE_HEADER_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")


def _resolve_header_id(raw_value: str | None) -> str:
    if raw_value is not None:
        trimmed = raw_value.strip()
        if _SAFE_HEADER_ID_RE.fullmatch(trimmed):
            return trimmed
    return str(uuid.uuid4())


class _BodyLimitExceeded(Exception):
    """Internal sentinel raised when streamed request body exceeds byte budget."""


class RequestContextMiddleware:
    """ASGI middleware enforcing request/correlation IDs, body limits, and security headers."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_body_bytes: int = 1_048_576,
        max_upload_body_bytes: int = 52_428_800,
    ) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes
        self.max_upload_body_bytes = max_upload_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        request_id = _resolve_header_id(request.headers.get("X-Request-ID"))
        correlation_id = _resolve_header_id(
            request.headers.get("X-Correlation-ID") or request_id
        )
        tenant_header = request.headers.get("X-Tenant-Firm-ID")
        safe_firm_id = (
            tenant_header.strip()
            if tenant_header and _SAFE_HEADER_ID_RE.fullmatch(tenant_header.strip())
            else None
        )

        request.state.request_id = request_id
        request.state.correlation_id = correlation_id

        tokens = set_log_context(
            request_id=request_id,
            correlation_id=correlation_id,
            firm_id=safe_firm_id,
        )
        start = time.perf_counter()
        response_status = status.HTTP_500_INTERNAL_SERVER_ERROR

        effective_max_bytes = (
            self.max_upload_body_bytes
            if request.url.path.endswith("/documents/upload")
            else self.max_body_bytes
        )

        # Fast-reject declared oversized Content-Length before reading body
        content_length_raw = request.headers.get("content-length")
        if content_length_raw is not None:
            try:
                content_length = int(content_length_raw)
            except ValueError:
                content_length = -1
            if content_length < 0:
                resp = JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content=build_error_payload(
                        code="invalid_content_length",
                        message="Invalid Content-Length header",
                        request=request,
                    ),
                )
                await self._send_with_headers(
                    resp, scope, receive, send, request_id, correlation_id
                )
                reset_log_context(tokens)
                return
            if content_length > effective_max_bytes:
                resp = JSONResponse(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    content=build_error_payload(
                        code="payload_too_large",
                        message=f"Request payload exceeds maximum limit of {effective_max_bytes} bytes",
                        request=request,
                    ),
                )
                await self._send_with_headers(
                    resp, scope, receive, send, request_id, correlation_id
                )
                reset_log_context(tokens)
                return

        bytes_seen = 0

        async def bounded_receive() -> Message:
            nonlocal bytes_seen
            message = await receive()
            if message["type"] == "http.request":
                chunk = message.get("body", b"")
                bytes_seen += len(chunk)
                if bytes_seen > effective_max_bytes:
                    raise _BodyLimitExceeded()
            return message

        async def send_with_security_headers(message: Message) -> None:
            nonlocal response_status
            if message["type"] == "http.response.start":
                response_status = int(message["status"])
                headers = list(message.get("headers", []))
                headers_to_add = [
                    (b"x-request-id", request_id.encode("ascii")),
                    (b"x-correlation-id", correlation_id.encode("ascii")),
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"strict-origin-when-cross-origin"),
                    (b"cache-control", b"no-store"),
                    (b"permissions-policy", b"geolocation=(), camera=(), microphone=()"),
                ]
                if not (
                    request.url.path.endswith("/docs")
                    or request.url.path.endswith("/redoc")
                ):
                    headers_to_add.append(
                        (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'")
                    )
                existing_names = {k.lower() for k, _ in headers}
                for key, val in headers_to_add:
                    if key not in existing_names:
                        headers.append((key, val))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, bounded_receive, send_with_security_headers)
        except _BodyLimitExceeded:
            resp = JSONResponse(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                content=build_error_payload(
                    code="payload_too_large",
                    message=f"Request payload exceeds maximum limit of {effective_max_bytes} bytes",
                    request=request,
                ),
            )
            response_status = status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
            await self._send_with_headers(
                resp, scope, receive, send, request_id, correlation_id
            )
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.info(
                "HTTP %s %s -> %s",
                request.method,
                request.url.path,
                response_status,
                extra={
                    "http_method": request.method,
                    "http_path": request.url.path,
                    "status_code": response_status,
                    "duration_ms": duration_ms,
                },
            )
            reset_log_context(tokens)

    @staticmethod
    async def _send_with_headers(
        response: Response,
        scope: Scope,
        receive: Receive,
        send: Send,
        request_id: str,
        correlation_id: str,
    ) -> None:
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Correlation-ID"] = correlation_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=()"
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        await response(scope, receive, send)
