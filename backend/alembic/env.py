"""Alembic migration environment configured for ClientVault Phase 1."""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.db.base import Base
from app.db import models  # noqa: F401 - ensures all ORM tables register on Base.metadata

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _resolve_migration_url() -> str:
    url = (
        os.environ.get("CLIENTVAULT_MIGRATOR_DATABASE_URL", "").strip()
        or os.environ.get("CLIENTVAULT_DATABASE_URL", "").strip()
        or config.get_main_option("sqlalchemy.url", "").strip()
    )
    if not url:
        raise RuntimeError(
            "Set CLIENTVAULT_MIGRATOR_DATABASE_URL or CLIENTVAULT_DATABASE_URL before running Alembic."
        )
    return url


def run_migrations_offline() -> None:
    url = _resolve_migration_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _resolve_migration_url()
    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
