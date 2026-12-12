"""Environment-driven database configuration without hardcoded secrets."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class DatabaseSettings:
    """Immutable database connection and pool configuration."""

    database_url: str
    migrator_database_url: str | None
    pool_size: int
    max_overflow: int
    pool_timeout_seconds: int
    pool_recycle_seconds: int
    evidence_storage_backend: str
    evidence_base_path: str
    backup_dir: str
    encryption_key_id: str


def get_database_settings(*, require_runtime_url: bool = True) -> DatabaseSettings:
    """Load database settings from environment variables.

    Raises RuntimeError if required connection strings are absent when requested.
    """
    runtime_url = os.environ.get("CLIENTVAULT_DATABASE_URL", "").strip()
    migrator_url = os.environ.get("CLIENTVAULT_MIGRATOR_DATABASE_URL", "").strip() or None

    if require_runtime_url and not runtime_url:
        raise RuntimeError(
            "CLIENTVAULT_DATABASE_URL is required and must not be hardcoded."
        )

    return DatabaseSettings(
        database_url=runtime_url,
        migrator_database_url=migrator_url,
        pool_size=int(os.environ.get("DB_POOL_SIZE", "10")),
        max_overflow=int(os.environ.get("DB_MAX_OVERFLOW", "10")),
        pool_timeout_seconds=int(os.environ.get("DB_POOL_TIMEOUT_SECONDS", "30")),
        pool_recycle_seconds=int(os.environ.get("DB_POOL_RECYCLE_SECONDS", "1800")),
        evidence_storage_backend=os.environ.get(
            "CLIENTVAULT_EVIDENCE_STORAGE_BACKEND", "configurable_fs"
        ),
        evidence_base_path=os.environ.get(
            "CLIENTVAULT_EVIDENCE_BASE_PATH", "./storage/evidence"
        ),
        backup_dir=os.environ.get("CLIENTVAULT_BACKUP_DIR", "./storage/backups"),
        encryption_key_id=os.environ.get(
            "CLIENTVAULT_ENCRYPTION_KEY_ID", "local-dev-kms-key-v1"
        ),
    )
