"""Phase 2 tests: App factory, config validation, versioned API, error handling, and logging."""

from __future__ import annotations

import io
import json
import logging

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError as PydanticValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError

from app.api.dependencies import get_app_settings, get_filter_params, get_pagination_params
from app.core.config import AppSettings
from app.core.exceptions import ClientVaultError, ConflictError
from app.core.logging import configure_logging
from app.main import create_app
from app.schemas.common import FilterParams, PaginationParams
from tests.conftest import ClusterUrls


def test_config_validation_and_environment_rules() -> None:
    dev = AppSettings(
        env="development",
        database_url="postgresql+psycopg://clientvault_app:devpw@localhost:5432/clientvault",
    )
    assert dev.api_prefix == "/api/v1"
    summary = dev.safe_summary()
    assert "database_url" not in summary
    assert "devpw" not in json.dumps(summary)

    # Staging/production reject wildcard CORS, placeholder credentials, default KMS key, and docs in prod
    with pytest.raises(PydanticValidationError):
        AppSettings(
            env="production",
            cors_origins=["*"],
            database_url="postgresql+psycopg://clientvault_app:strongpw@db:5432/cv",
            encryption_key_id="kms-prod-key-1",
            docs_enabled=False,
        )

    with pytest.raises(PydanticValidationError):
        AppSettings(
            env="staging",
            cors_origins=["https://app.example.com"],
            database_url="postgresql+psycopg://clientvault_app:CHANGE_ME@db:5432/cv",
            encryption_key_id="kms-staging-1",
        )

    with pytest.raises(PydanticValidationError):
        AppSettings(
            env="production",
            cors_origins=["https://app.example.com"],
            database_url="postgresql+psycopg://clientvault_app:strongpw@db:5432/cv",
            encryption_key_id="kms-prod-1",
            docs_enabled=True,
        )

    with pytest.raises(PydanticValidationError):
        AppSettings(
            env="development",
            redis_required=True,
            redis_url=None,
        )

    with pytest.raises(PydanticValidationError):
        AppSettings(
            env="development",
            database_url="mysql://bad:pw@localhost/db",
        )


def test_app_factory_startup_shutdown_and_versioned_routing(
    pg_cluster: ClusterUrls, app_engine
) -> None:
    settings = AppSettings(
        env="test",
        database_url=pg_cluster.app_url,
        cors_origins=["http://localhost:3000"],
        docs_enabled=True,
    )
    app = create_app(settings=settings, engine_override=app_engine)

    with TestClient(app) as client:
        assert hasattr(app.state, "container")
        assert app.state.container.session_factory is not None

        live = client.get(
            "/api/v1/health/live",
            headers={"Origin": "http://localhost:3000", "X-Request-ID": "req-123"},
        )
        assert live.status_code == 200
        body = live.json()
        assert body["status"] == "alive"
        assert body["environment"] == "test"
        assert live.headers["X-Request-ID"] == "req-123"
        assert live.headers["X-Correlation-ID"] == "req-123"
        assert live.headers["X-Content-Type-Options"] == "nosniff"
        assert live.headers["X-Frame-Options"] == "DENY"
        assert live.headers["Access-Control-Allow-Origin"] == "http://localhost:3000"

        meta = client.get("/api/v1/meta")
        assert meta.status_code == 200
        assert meta.json()["data"]["api_version"] == "v1"
        assert meta.json()["data"]["pagination_defaults"]["max_page_size"] == 100

        openapi = client.get("/api/v1/openapi.json")
        assert openapi.status_code == 200
        assert "/api/v1/health/live" in openapi.json()["paths"]


def test_readiness_endpoint_postgres_and_optional_redis(
    pg_cluster: ClusterUrls, app_engine
) -> None:
    settings = AppSettings(
        env="test",
        database_url=pg_cluster.app_url,
        redis_required=False,
    )
    app = create_app(settings=settings, engine_override=app_engine)

    with TestClient(app) as client:
        ready = client.get("/api/v1/health/ready")
        assert ready.status_code == 200
        payload = ready.json()
        assert payload["status"] == "ready"
        checks = {item["name"]: item for item in payload["checks"]}
        assert checks["postgresql"]["status"] == "healthy"
        assert checks["redis"]["status"] == "disabled"
        assert checks["redis"]["required"] is False

    # Required Redis configured to unreachable endpoint -> 503 not_ready without leaking secret password
    bad_redis_settings = AppSettings(
        env="test",
        database_url=pg_cluster.app_url,
        redis_url="redis://:super-secret-redis-pw@127.0.0.1:1/0",
        redis_required=True,
        redis_connect_timeout_seconds=0.2,
        redis_socket_timeout_seconds=0.2,
    )
    bad_app = create_app(settings=bad_redis_settings, engine_override=app_engine)
    with TestClient(bad_app) as client:
        resp = client.get("/api/v1/health/ready")
        assert resp.status_code == 503
        data = resp.json()
        assert data["status"] == "not_ready"
        assert "super-secret-redis-pw" not in json.dumps(data)


def test_request_validation_payload_limit_and_error_handling(
    pg_cluster: ClusterUrls, app_engine
) -> None:
    settings = AppSettings(
        env="test",
        database_url=pg_cluster.app_url,
        max_request_body_bytes=1024,
    )
    app = create_app(settings=settings, engine_override=app_engine)

    test_router = APIRouter(prefix="/api/v1/_test")

    class SampleInput(BaseModel):
        name: str

    @test_router.post("/echo")
    def echo(
        payload: SampleInput,
        pagination: PaginationParams = Depends(get_pagination_params),
        filtering: FilterParams = Depends(get_filter_params),
        _cfg: AppSettings = Depends(get_app_settings),
    ) -> dict:
        return {"name": payload.name, "page": pagination.page, "sort": filtering.sort_by}

    @test_router.get("/conflict")
    def raise_conflict() -> None:
        raise ConflictError("Version conflict")

    @test_router.get("/sa-integrity")
    def raise_sa_integrity() -> None:
        raise IntegrityError("INSERT ...", {}, Exception("duplicate key secret_value"))

    @test_router.get("/sa-rls")
    def raise_sa_rls() -> None:
        raise ProgrammingError("SELECT ...", {}, Exception("permission denied"))

    @test_router.get("/sa-op")
    def raise_sa_op() -> None:
        raise OperationalError("SELECT ...", {}, Exception("postgresql://user:pw@host/db"))

    app.include_router(test_router)

    with TestClient(app, raise_server_exceptions=False) as client:
        # 1. Invalid request body -> standard 422 ErrorResponse
        r422 = client.post("/api/v1/_test/echo", json={"wrong": 1})
        assert r422.status_code == 422
        assert r422.json()["error"]["code"] == "validation_error"
        assert r422.json()["error"]["request_id"] is not None

        # 2. Invalid pagination -> 422
        r_page = client.post("/api/v1/_test/echo?page=0", json={"name": "ok"})
        assert r_page.status_code == 422

        # 3. Domain error -> 409
        r409 = client.get("/api/v1/_test/conflict")
        assert r409.status_code == 409
        assert r409.json()["error"]["code"] == "conflict"

        # 4. SQLAlchemy errors mapped safely without leaking SQL or passwords
        assert client.get("/api/v1/_test/sa-integrity").status_code == 409
        assert client.get("/api/v1/_test/sa-rls").status_code == 403
        r503 = client.get("/api/v1/_test/sa-op")
        assert r503.status_code == 503
        assert "postgresql://" not in r503.text
        assert "pw@" not in r503.text

        # 5. Payload size limit enforced (413)
        oversized = {"name": "x" * 2048}
        r413 = client.post("/api/v1/_test/echo", json=oversized)
        assert r413.status_code == 413
        assert r413.json()["error"]["code"] == "payload_too_large"

        # 6. Malicious/newlines in X-Request-ID are sanitized (replaced with UUID)
        clean_resp = client.get(
            "/api/v1/health/live",
            headers={"X-Request-ID": "bad\nlog\rinjection"},
        )
        assert "\n" not in clean_resp.headers["X-Request-ID"]
        assert "\r" not in clean_resp.headers["X-Request-ID"]


def test_structured_logging_and_secret_redaction() -> None:
    configure_logging(level="INFO", log_format="json")
    logger = logging.getLogger("clientvault.test_redact")
    stream = io.StringIO()
    root_cv = logging.getLogger("clientvault")
    handler = root_cv.handlers[0]
    old_stream = handler.stream
    handler.stream = stream
    try:
        logger.info(
            "Connect postgresql+psycopg://app:supersecret@db:5432/cv and Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc.def",
            extra={"password": "raw-password", "database_url": "postgresql://u:p@h/d", "safe": "ok"},
        )
    finally:
        handler.stream = old_stream

    line = stream.getvalue().strip()
    parsed = json.loads(line)
    assert "supersecret" not in line
    assert "eyJhbGciOiJIUzI1NiJ9" not in line
    assert "raw-password" not in line
    assert parsed["context"]["password"] == "[REDACTED]"
    assert parsed["context"]["database_url"] == "[REDACTED]"
    assert parsed["context"]["safe"] == "ok"
