"""Pydantic v2 environment-driven application settings with strict validation."""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.db.config import DatabaseSettings
from app.security.network import IPNetwork, parse_trusted_proxy_cidrs

EnvironmentName = Literal["development", "test", "staging", "production"]
LogLevelName = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LogFormatName = Literal["json", "text"]
StorageBackendName = Literal["configurable_fs", "s3_compatible", "azure_blob", "gcs"]

_PLACEHOLDER_MARKERS = ("change_me", "placeholder", "example-secret", "replace_me")
_EXTERNAL_AI_PROVIDERS = ("openai_compatible", "anthropic")


def _has_placeholder(value: str) -> bool:
    lowered = value.lower()
    return any(marker in lowered for marker in _PLACEHOLDER_MARKERS)


class AppSettings(BaseSettings):
    """Centralized validated configuration for ClientVault backend."""

    model_config = SettingsConfigDict(
        env_prefix="CLIENTVAULT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Environment and identity
    env: EnvironmentName = "development"
    app_name: str = Field(default="ClientVault API", min_length=1, max_length=120)
    app_version: str = Field(default="0.3.0", min_length=1, max_length=40)

    # Logging
    log_level: LogLevelName = "INFO"
    log_format: LogFormatName = "json"

    # API & security limits
    api_prefix: str = "/api/v1"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])
    max_request_body_bytes: int = Field(default=1_048_576, ge=1024, le=52_428_800)
    request_timeout_seconds: int = Field(default=30, ge=1, le=300)
    docs_enabled: bool = True

    # Database (reuses Phase 1 DatabaseSettings contract)
    database_url: SecretStr | None = None
    migrator_database_url: SecretStr | None = None
    db_pool_size: int = Field(
        default=10,
        ge=1,
        le=100,
        validation_alias=AliasChoices("DB_POOL_SIZE", "CLIENTVAULT_DB_POOL_SIZE"),
    )
    db_max_overflow: int = Field(
        default=10,
        ge=0,
        le=100,
        validation_alias=AliasChoices("DB_MAX_OVERFLOW", "CLIENTVAULT_DB_MAX_OVERFLOW"),
    )
    db_pool_timeout_seconds: int = Field(
        default=30,
        ge=1,
        le=120,
        validation_alias=AliasChoices(
            "DB_POOL_TIMEOUT_SECONDS", "CLIENTVAULT_DB_POOL_TIMEOUT_SECONDS"
        ),
    )
    db_pool_recycle_seconds: int = Field(
        default=1800,
        ge=60,
        le=86400,
        validation_alias=AliasChoices(
            "DB_POOL_RECYCLE_SECONDS", "CLIENTVAULT_DB_POOL_RECYCLE_SECONDS"
        ),
    )

    # Optional Redis cache & coordination
    redis_url: SecretStr | None = None
    redis_required: bool = False
    redis_socket_timeout_seconds: float = Field(default=2.0, gt=0.0, le=30.0)
    redis_connect_timeout_seconds: float = Field(default=2.0, gt=0.0, le=30.0)
    redis_default_ttl_seconds: int = Field(default=300, ge=10, le=86400)

    # Background worker retry policy
    job_max_attempts: int = Field(default=3, ge=1, le=10)
    job_base_backoff_seconds: float = Field(default=2.0, ge=0.1, le=60.0)
    job_max_backoff_seconds: float = Field(default=60.0, ge=1.0, le=3600.0)

    # Evidence storage and KMS key reference
    evidence_storage_backend: StorageBackendName = "configurable_fs"
    evidence_base_path: str = "./storage/evidence"
    backup_dir: str = "./storage/backups"
    encryption_key_id: str = "local-dev-kms-key-v1"
    max_document_upload_bytes: int = Field(default=52_428_800, ge=1024, le=52_428_800)
    max_document_pages: int = Field(default=200, ge=1, le=1000)
    av_scan_enabled: bool = True
    av_require_daemon: bool = False
    av_connect_timeout_seconds: float = Field(default=5.0, ge=0.5, le=60.0)
    av_timeout_seconds: float = Field(default=60.0, ge=1.0, le=180.0)
    av_max_scan_bytes: int = Field(default=52_428_800, ge=1024, le=104_857_600)
    clamd_socket_path: str | None = Field(default=None, max_length=255)
    clamd_host: str | None = Field(default=None, max_length=128)
    clamd_port: int = Field(default=3310, ge=1, le=65535)

    # Phase 5 / 5.2 AI Processing, OCR & Model Orchestration (External LLM API primary, Ollama optional)
    ocr_provider: Literal["auto", "pdf_text", "tesseract", "pdftoppm", "disabled"] = "auto"
    ocr_language: str = Field(default="eng", min_length=2, max_length=32)
    ocr_pdf_dpi: int = Field(default=200, ge=72, le=600)
    ocr_max_image_bytes: int = Field(default=52_428_800, ge=1024, le=104_857_600)
    ocr_timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)
    ocr_confidence_review_threshold: float = Field(default=0.80, ge=0.0, le=1.0)
    ai_provider: Literal["disabled", "ollama", "openai_compatible", "anthropic"] = "disabled"
    ai_fallback_provider: Literal["none", "ollama", "openai_compatible", "anthropic"] = "none"
    ai_allow_external_provider: bool = False
    ai_require_firm_consent: bool = True
    ollama_base_url: str = Field(default="http://127.0.0.1:11434", max_length=255)
    external_ai_base_url: str | None = Field(default="https://api.openai.com", max_length=255)
    external_ai_api_key: SecretStr | None = None
    anthropic_base_url: str = Field(default="https://api.anthropic.com", max_length=255)
    anthropic_api_key: SecretStr | None = None
    ai_extraction_model: str = Field(default="gpt-4o-mini", min_length=1, max_length=128)
    ai_analysis_model: str = Field(default="gpt-4o-mini", min_length=1, max_length=128)
    ai_request_timeout_seconds: float = Field(default=60.0, ge=1.0, le=300.0)
    ai_max_retries: int = Field(default=2, ge=0, le=5)
    ai_max_input_chars: int = Field(default=60_000, ge=1000, le=500_000)
    ai_circuit_breaker_threshold: int = Field(default=3, ge=1, le=20)
    ai_circuit_breaker_cooldown_seconds: float = Field(default=60.0, ge=5.0, le=3600.0)
    ai_cost_per_1m_input_tokens_usd: float = Field(default=0.15, ge=0.0, le=1000.0)
    ai_cost_per_1m_output_tokens_usd: float = Field(default=0.60, ge=0.0, le=1000.0)
    ai_extraction_confidence_review_threshold: float = Field(default=0.85, ge=0.0, le=1.0)
    ai_reconciliation_fuzzy_enabled: bool = True
    ai_reconciliation_fuzzy_threshold: float = Field(default=0.72, ge=0.0, le=1.0)

    # Phase 1 RAG & Embedding Architecture
    embedding_provider: Literal["deterministic_hash", "ollama", "openai_compatible"] = "deterministic_hash"
    embedding_model: str = Field(default="hash-256-v1", min_length=1, max_length=128)
    embedding_dimensions: int = Field(default=256, ge=32, le=4096)
    rag_chunk_size_chars: int = Field(default=1200, ge=200, le=8000)
    rag_chunk_overlap_chars: int = Field(default=200, ge=0, le=2000)
    rag_rrf_k: int = Field(default=60, ge=1, le=500)
    rag_min_confidence_score: float = Field(default=0.15, ge=0.0, le=1.0)
    rag_top_k_default: int = Field(default=8, ge=1, le=50)
    rag_max_dense_candidates: int = Field(default=2000, ge=50, le=20000)
    rag_abac_strict_client_grants: bool = False

    # Phase 4 LLM Evaluation & Observability
    ai_model_pricing_usd: dict[str, dict[str, float]] = Field(
        default_factory=lambda: {
            "gpt-4o-mini": {"input_per_1m": 0.15, "output_per_1m": 0.60},
            "gpt-4o": {"input_per_1m": 2.50, "output_per_1m": 10.00},
            "claude-3-5-sonnet": {"input_per_1m": 3.00, "output_per_1m": 15.00},
            "claude-3-5-haiku": {"input_per_1m": 0.80, "output_per_1m": 4.00},
            "ollama": {"input_per_1m": 0.0, "output_per_1m": 0.0},
            "deterministic_fallback": {"input_per_1m": 0.0, "output_per_1m": 0.0},
            "hash-256-v1": {"input_per_1m": 0.0, "output_per_1m": 0.0},
        }
    )
    eval_default_regression_tolerance: float = Field(default=0.05, ge=0.0, le=1.0)
    eval_min_pass_rate: float = Field(default=0.80, ge=0.0, le=1.0)
    eval_max_hallucination_rate: float = Field(default=0.05, ge=0.0, le=1.0)
    eval_evaluator_version: str = Field(default="eval-v1.0.0", min_length=1, max_length=64)
    trace_retention_max_metadata_chars: int = Field(default=4096, ge=256, le=32768)

    # Phase 3 IAM: Argon2id, Sessions, MFA, and Abuse Protection
    argon2_time_cost: int = Field(default=3, ge=1, le=20)
    argon2_memory_cost_kib: int = Field(default=65536, ge=16384, le=1_048_576)
    argon2_parallelism: int = Field(default=4, ge=1, le=16)

    session_cookie_name: str = Field(default="cv_session", min_length=1, max_length=64)
    session_csrf_cookie_name: str = Field(default="cv_csrf", min_length=1, max_length=64)
    session_cookie_secure: bool = False
    session_cookie_samesite: Literal["lax", "strict"] = "lax"
    session_idle_timeout_minutes: int = Field(default=30, ge=5, le=1440)
    session_absolute_timeout_hours: int = Field(default=12, ge=1, le=168)
    session_remember_absolute_hours: int = Field(default=168, ge=1, le=720)

    invitation_ttl_hours: int = Field(default=72, ge=1, le=720)
    email_verification_ttl_minutes: int = Field(default=60, ge=5, le=1440)
    password_reset_ttl_minutes: int = Field(default=30, ge=5, le=240)

    mfa_issuer_name: str = Field(default="ClientVault", min_length=1, max_length=64)
    mfa_encryption_key: SecretStr | None = None
    document_encryption_key: SecretStr | None = None
    document_encryption_keys: dict[str, str] = Field(default_factory=dict)
    backup_encryption_key: SecretStr | None = None

    auth_rate_limit_window_seconds: int = Field(default=300, ge=30, le=3600)
    login_max_attempts_per_ip: int = Field(default=20, ge=3, le=500)
    login_max_attempts_per_account: int = Field(default=5, ge=2, le=50)
    account_lockout_minutes: int = Field(default=15, ge=1, le=1440)
    reset_max_attempts_per_window: int = Field(default=5, ge=2, le=50)
    mfa_max_attempts_per_window: int = Field(default=5, ge=2, le=20)
    mfa_enroll_init_max_attempts_per_window: int = Field(default=5, ge=2, le=20)
    mfa_aggregate_max_attempts_per_window: int | None = Field(default=None, ge=3, le=50)
    rate_limit_require_redis_in_prod: bool = True
    compromised_password_check_enabled: bool = False
    trusted_proxy_cidrs: list[str] = Field(default_factory=list)

    @field_validator("api_prefix")
    @classmethod
    def _validate_api_prefix(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if not cleaned.startswith("/"):
            raise ValueError("api_prefix must start with '/'")
        return cleaned

    @field_validator("cors_origins")
    @classmethod
    def _validate_cors_origins(cls, origins: list[str]) -> list[str]:
        validated: list[str] = []
        for origin in origins:
            item = origin.strip().rstrip("/")
            if not item:
                continue
            if item != "*" and not (
                item.startswith("http://") or item.startswith("https://")
            ):
                raise ValueError(
                    f"Invalid CORS origin '{origin}'; must use http:// or https://"
                )
            validated.append(item)
        return validated

    @field_validator("external_ai_api_key", "anthropic_api_key", "mfa_encryption_key")
    @classmethod
    def _normalize_optional_secret(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        raw = value.get_secret_value().strip()
        return SecretStr(raw) if raw else None

    @field_validator("database_url", "migrator_database_url")
    @classmethod
    def _validate_postgres_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        raw = value.get_secret_value().strip()
        if not raw:
            return None
        if not (
            raw.startswith("postgresql+psycopg://")
            or raw.startswith("postgresql://")
        ):
            raise ValueError(
                "Database URL must use 'postgresql+psycopg://' or 'postgresql://'"
            )
        return SecretStr(raw)

    @field_validator("redis_url")
    @classmethod
    def _validate_redis_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        raw = value.get_secret_value().strip()
        if not raw:
            return None
        if not (raw.startswith("redis://") or raw.startswith("rediss://")):
            raise ValueError("redis_url must use 'redis://' or 'rediss://' scheme")
        return SecretStr(raw)

    @field_validator("trusted_proxy_cidrs")
    @classmethod
    def _validate_trusted_proxy_cidrs(cls, cidrs: list[str]) -> list[str]:
        cleaned = [item.strip() for item in cidrs if item.strip()]
        parse_trusted_proxy_cidrs(cleaned)
        return cleaned

    @model_validator(mode="after")
    def _validate_environment_invariants(self) -> AppSettings:
        if (
            self.mfa_aggregate_max_attempts_per_window is not None
            and self.mfa_aggregate_max_attempts_per_window
            < max(self.mfa_max_attempts_per_window, self.mfa_enroll_init_max_attempts_per_window)
        ):
            raise ValueError(
                "mfa_aggregate_max_attempts_per_window must be >= individual MFA attempt limits"
            )
        if self.job_max_backoff_seconds < self.job_base_backoff_seconds:
            raise ValueError(
                "job_max_backoff_seconds must be >= job_base_backoff_seconds"
            )

        if (
            self.ai_provider in _EXTERNAL_AI_PROVIDERS
            or self.ai_fallback_provider in _EXTERNAL_AI_PROVIDERS
            or self.embedding_provider in _EXTERNAL_AI_PROVIDERS
        ) and not self.ai_allow_external_provider:
            raise ValueError(
                "CLIENTVAULT_AI_ALLOW_EXTERNAL_PROVIDER=true is required for external AI providers"
            )

        if self.redis_required and self.redis_url is None:
            raise ValueError(
                "CLIENTVAULT_REDIS_URL is required when CLIENTVAULT_REDIS_REQUIRED=true"
            )

        if self.env in ("staging", "production"):
            if "*" in self.cors_origins:
                raise ValueError(
                    "Wildcard '*' CORS origin is forbidden in staging/production"
                )
            if self.database_url is None:
                raise ValueError(
                    "CLIENTVAULT_DATABASE_URL is required in staging/production"
                )
            raw_db = self.database_url.get_secret_value()
            if _has_placeholder(raw_db):
                raise ValueError(
                    "Placeholder credentials are forbidden in staging/production database_url"
                )
            if self.encryption_key_id == "local-dev-kms-key-v1":
                raise ValueError(
                    "Default local KMS key ID is forbidden in staging/production"
                )
            if self.env == "production" and self.docs_enabled:
                raise ValueError(
                    "OpenAPI docs must be explicitly disabled (CLIENTVAULT_DOCS_ENABLED=false) in production"
                )
            if not self.session_cookie_secure:
                raise ValueError(
                    "CLIENTVAULT_SESSION_COOKIE_SECURE=true is required in staging/production"
                )
            if self.mfa_encryption_key is None or _has_placeholder(
                self.mfa_encryption_key.get_secret_value()
            ) or len(self.mfa_encryption_key.get_secret_value().strip()) < 32:
                raise ValueError(
                    "Non-placeholder CLIENTVAULT_MFA_ENCRYPTION_KEY (>=32 chars) is required in staging/production"
                )
            if self.document_encryption_key is not None:
                doc_key_val = self.document_encryption_key.get_secret_value().strip()
                if _has_placeholder(doc_key_val) or len(doc_key_val) < 32:
                    raise ValueError(
                        "CLIENTVAULT_DOCUMENT_ENCRYPTION_KEY must be >=32 non-placeholder chars in staging/production"
                    )
            for rot_kid, rot_mat in self.document_encryption_keys.items():
                if not rot_kid or _has_placeholder(rot_mat) or len(rot_mat.strip()) < 32:
                    raise ValueError(
                        f"Retired document encryption key '{rot_kid}' must be >=32 non-placeholder chars"
                    )
            if self.backup_encryption_key is not None:
                bkp_val = self.backup_encryption_key.get_secret_value().strip()
                if _has_placeholder(bkp_val) or len(bkp_val) < 32:
                    raise ValueError(
                        "CLIENTVAULT_BACKUP_ENCRYPTION_KEY must be >=32 non-placeholder chars in staging/production"
                    )
            if self.redis_url is not None and _has_placeholder(
                self.redis_url.get_secret_value()
            ):
                raise ValueError(
                    "Placeholder credentials are forbidden in staging/production redis_url"
                )
            if self.migrator_database_url is not None and _has_placeholder(
                self.migrator_database_url.get_secret_value()
            ):
                raise ValueError(
                    "Placeholder credentials are forbidden in staging/production migrator_database_url"
                )
            if self.rate_limit_require_redis_in_prod and self.redis_url is None:
                raise ValueError(
                    "CLIENTVAULT_REDIS_URL is required in staging/production for distributed rate limiting"
                )
            if self.av_require_daemon and not (self.clamd_socket_path or self.clamd_host):
                raise ValueError(
                    "CLIENTVAULT_CLAMD_HOST or CLIENTVAULT_CLAMD_SOCKET_PATH is required when av_require_daemon=true"
                )
            if "openai_compatible" in (self.ai_provider, self.ai_fallback_provider):
                if self.external_ai_api_key is None or _has_placeholder(
                    self.external_ai_api_key.get_secret_value()
                ):
                    raise ValueError(
                        "Non-placeholder CLIENTVAULT_EXTERNAL_AI_API_KEY is required for openai_compatible in staging/production"
                    )
            if "anthropic" in (self.ai_provider, self.ai_fallback_provider):
                if self.anthropic_api_key is None or _has_placeholder(
                    self.anthropic_api_key.get_secret_value()
                ):
                    raise ValueError(
                        "Non-placeholder CLIENTVAULT_ANTHROPIC_API_KEY is required for anthropic in staging/production"
                    )

        return self

    def require_database_url(self) -> str:
        """Return runtime PostgreSQL URL or raise ConfigurationError-compatible ValueError."""
        if self.database_url is None:
            raise ValueError(
                "CLIENTVAULT_DATABASE_URL is required to initialize the database engine"
            )
        return self.database_url.get_secret_value()

    def to_database_settings(self) -> DatabaseSettings:
        """Convert AppSettings into Phase 1 DatabaseSettings without duplicating config logic."""
        return DatabaseSettings(
            database_url=self.require_database_url(),
            migrator_database_url=(
                self.migrator_database_url.get_secret_value()
                if self.migrator_database_url is not None
                else None
            ),
            pool_size=self.db_pool_size,
            max_overflow=self.db_max_overflow,
            pool_timeout_seconds=self.db_pool_timeout_seconds,
            pool_recycle_seconds=self.db_pool_recycle_seconds,
            evidence_storage_backend=self.evidence_storage_backend,
            evidence_base_path=self.evidence_base_path,
            backup_dir=self.backup_dir,
            encryption_key_id=self.encryption_key_id,
        )

    def effective_mfa_aggregate_limit(self) -> int:
        """Return aggregate MFA attempt budget across enrollment and verification endpoints."""
        if self.mfa_aggregate_max_attempts_per_window is not None:
            return self.mfa_aggregate_max_attempts_per_window
        return self.mfa_max_attempts_per_window + self.mfa_enroll_init_max_attempts_per_window

    def parsed_trusted_proxies(self) -> tuple[IPNetwork, ...]:
        """Return validated IPv4/IPv6 network objects for trusted reverse proxies."""
        return parse_trusted_proxy_cidrs(self.trusted_proxy_cidrs)

    def safe_summary(self) -> dict[str, Any]:
        """Return non-sensitive configuration metadata safe for internal diagnostics."""
        return {
            "app_name": self.app_name,
            "app_version": self.app_version,
            "env": self.env,
            "api_prefix": self.api_prefix,
            "docs_enabled": self.docs_enabled,
            "db_pool_size": self.db_pool_size,
            "db_max_overflow": self.db_max_overflow,
            "redis_configured": self.redis_url is not None,
            "redis_required": self.redis_required,
            "evidence_storage_backend": self.evidence_storage_backend,
            "trusted_proxy_count": len(self.trusted_proxy_cidrs),
            "ai_provider": self.ai_provider,
            "ai_fallback_provider": self.ai_fallback_provider,
            "ai_allow_external_provider": self.ai_allow_external_provider,
            "ai_require_firm_consent": self.ai_require_firm_consent,
            "av_require_daemon": self.av_require_daemon,
            "ocr_provider": self.ocr_provider,
            "ocr_language": self.ocr_language,
            "ocr_pdf_dpi": self.ocr_pdf_dpi,
        }


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """Return cached validated AppSettings instance."""
    return AppSettings()
