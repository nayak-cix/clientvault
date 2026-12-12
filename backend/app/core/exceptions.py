"""Centralized domain exceptions and safe FastAPI error handlers."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from .logging import get_correlation_id, get_request_id

logger = logging.getLogger("clientvault.exceptions")


class ClientVaultError(Exception):
    """Base application error serialized via standard API error envelope."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "internal_error",
        status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
        details: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details or []


class ConfigurationError(ClientVaultError):
    def __init__(self, message: str = "Invalid backend configuration") -> None:
        super().__init__(
            message,
            code="configuration_error",
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


class ValidationError(ClientVaultError):
    def __init__(
        self,
        message: str = "Request validation failed",
        *,
        details: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(
            message,
            code="validation_error",
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            details=details,
        )


class TenantContextError(ClientVaultError):
    def __init__(self, message: str = "Valid tenant context is required") -> None:
        super().__init__(
            message,
            code="tenant_context_error",
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class NotFoundError(ClientVaultError):
    def __init__(self, message: str = "Requested resource was not found") -> None:
        super().__init__(
            message,
            code="not_found",
            status_code=status.HTTP_404_NOT_FOUND,
        )


class ConflictError(ClientVaultError):
    def __init__(self, message: str = "Resource state conflict") -> None:
        super().__init__(
            message,
            code="conflict",
            status_code=status.HTTP_409_CONFLICT,
        )


class PolicyViolationError(ClientVaultError):
    def __init__(self, message: str = "Operation violates domain or security policy") -> None:
        super().__init__(
            message,
            code="policy_violation",
            status_code=status.HTTP_403_FORBIDDEN,
        )


class AuthenticationError(ClientVaultError):
    def __init__(self, message: str = "Authentication required or invalid credentials") -> None:
        super().__init__(
            message,
            code="authentication_error",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )


class AuthorizationError(ClientVaultError):
    def __init__(self, message: str = "You do not have permission to perform this action") -> None:
        super().__init__(
            message,
            code="authorization_denied",
            status_code=status.HTTP_403_FORBIDDEN,
        )


class RateLimitExceededError(ClientVaultError):
    def __init__(
        self,
        message: str = "Too many requests; please try again later",
        *,
        retry_after_seconds: int = 60,
    ) -> None:
        super().__init__(
            message,
            code="rate_limit_exceeded",
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            details=[{"retry_after_seconds": retry_after_seconds}],
        )
        self.retry_after_seconds = retry_after_seconds


class PayloadTooLargeError(ClientVaultError):
    def __init__(self, message: str = "Request payload exceeds maximum allowed size") -> None:
        super().__init__(
            message,
            code="payload_too_large",
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
        )


class ServiceUnavailableError(ClientVaultError):
    def __init__(self, message: str = "Dependent service is unavailable") -> None:
        super().__init__(
            message,
            code="service_unavailable",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )


def build_error_payload(
    *,
    code: str,
    message: str,
    details: list[dict[str, Any]] | None = None,
    request: Request | None = None,
) -> dict[str, Any]:
    """Construct the canonical Phase 2 error response body without internal leakage."""
    req_id = (
        getattr(request.state, "request_id", None)
        if request is not None
        else None
    ) or get_request_id()
    corr_id = (
        getattr(request.state, "correlation_id", None)
        if request is not None
        else None
    ) or get_correlation_id()
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details or [],
            "request_id": req_id,
            "correlation_id": corr_id,
        }
    }


def register_exception_handlers(app: FastAPI) -> None:
    """Attach centralized exception handlers to a FastAPI application instance."""

    @app.exception_handler(ClientVaultError)
    async def _handle_clientvault_error(
        request: Request, exc: ClientVaultError
    ) -> JSONResponse:
        headers: dict[str, str] = {}
        if isinstance(exc, RateLimitExceededError):
            headers["Retry-After"] = str(exc.retry_after_seconds)
        return JSONResponse(
            status_code=exc.status_code,
            headers=headers,
            content=build_error_payload(
                code=exc.code,
                message=exc.message,
                details=exc.details,
                request=request,
            ),
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_request_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        safe_details = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": str(err.get("msg", "Invalid value")),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=build_error_payload(
                code="validation_error",
                message="Request validation failed",
                details=safe_details,
                request=request,
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        code = f"http_{exc.status_code}"
        message = str(exc.detail) if exc.detail else "HTTP request error"
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(code=code, message=message, request=request),
        )

    @app.exception_handler(SQLAlchemyError)
    async def _handle_sqlalchemy_error(
        request: Request, exc: SQLAlchemyError
    ) -> JSONResponse:
        logger.warning(
            "Database exception mapped safely: %s",
            type(exc).__name__,
        )
        if isinstance(exc, IntegrityError):
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content=build_error_payload(
                    code="database_integrity_conflict",
                    message="Operation violates database integrity or uniqueness constraints",
                    request=request,
                ),
            )
        if isinstance(exc, ProgrammingError):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content=build_error_payload(
                    code="database_policy_denied",
                    message="Operation denied by database authorization or row-level security policy",
                    request=request,
                ),
            )
        if isinstance(exc, OperationalError):
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content=build_error_payload(
                    code="database_unavailable",
                    message="Database connection is temporarily unavailable",
                    request=request,
                ),
            )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=build_error_payload(
                code="database_error",
                message="A database processing error occurred",
                request=request,
            ),
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected_error(
        request: Request, exc: Exception
    ) -> JSONResponse:
        logger.exception("Unhandled application error (%s)", type(exc).__name__)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=build_error_payload(
                code="internal_server_error",
                message="An unexpected internal error occurred",
                request=request,
            ),
        )
