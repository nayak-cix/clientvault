"""SQLAlchemy engine and pool-safe tenant-scoped session management."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from .config import DatabaseSettings


def create_db_engine(
    database_url: str,
    *,
    pool_size: int = 10,
    max_overflow: int = 10,
    pool_timeout: int = 30,
    pool_recycle: int = 1800,
) -> Engine:
    """Create a PostgreSQL SQLAlchemy engine with safe pool hygiene.

    Resets any session-level tenant GUC on checkin to prevent cross-tenant
    leakage across pooled connections.
    """
    engine = create_engine(
        database_url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
        pool_recycle=pool_recycle,
        pool_pre_ping=True,
        future=True,
    )

    @event.listens_for(engine, "checkin")
    def _reset_tenant_context_on_checkin(dbapi_connection, _connection_record) -> None:
        # Defense-in-depth: ensure pooled connections return idle with no residual tenant GUC.
        if dbapi_connection is None or getattr(dbapi_connection, "closed", False):
            return
        if not dbapi_connection.autocommit:
            dbapi_connection.rollback()
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("RESET app.current_firm_id")
            cursor.execute("RESET app.current_user_id")
            cursor.execute("RESET app.current_invitation_token_hash")
        finally:
            cursor.close()
        if not dbapi_connection.autocommit:
            dbapi_connection.commit()

    return engine


def engine_from_settings(settings: DatabaseSettings) -> Engine:
    """Construct an Engine directly from DatabaseSettings."""
    return create_db_engine(
        settings.database_url,
        pool_size=settings.pool_size,
        max_overflow=settings.max_overflow,
        pool_timeout=settings.pool_timeout_seconds,
        pool_recycle=settings.pool_recycle_seconds,
    )


@contextmanager
def tenant_session(
    session_factory: sessionmaker[Session],
    firm_id: uuid.UUID,
) -> Iterator[Session]:
    """Open an ACID transaction bound strictly to a single tenant UUID.

    Uses PostgreSQL transaction-local set_config(..., is_local => true) via
    parameterised SQL so the tenant context automatically clears when the
    transaction commits or rolls back.
    """
    if not isinstance(firm_id, uuid.UUID):
        raise TypeError("firm_id must be a valid uuid.UUID instance")

    session = session_factory()
    try:
        with session.begin():
            session.execute(
                text("SELECT set_config('app.current_firm_id', :firm_id, true)"),
                {"firm_id": str(firm_id)},
            )
            yield session
    finally:
        session.close()


@contextmanager
def user_scoped_session(
    session_factory: sessionmaker[Session],
    user_id: uuid.UUID,
) -> Iterator[Session]:
    """Open an ACID transaction bound to an authenticated user UUID (pre-firm selection).

    Sets transaction-local app.current_user_id so the user can inspect only their own
    firm_memberships and active member firms under FORCE ROW LEVEL SECURITY.
    """
    if not isinstance(user_id, uuid.UUID):
        raise TypeError("user_id must be a valid uuid.UUID instance")

    session = session_factory()
    try:
        with session.begin():
            session.execute(
                text("SELECT set_config('app.current_user_id', :user_id, true)"),
                {"user_id": str(user_id)},
            )
            yield session
    finally:
        session.close()


@contextmanager
def invitation_token_session(
    session_factory: sessionmaker[Session],
    token_hash: str,
) -> Iterator[Session]:
    """Open an ACID transaction scoped strictly to a single hashed invitation token."""
    session = session_factory()
    try:
        with session.begin():
            session.execute(
                text(
                    "SELECT set_config('app.current_invitation_token_hash', :token_hash, true)"
                ),
                {"token_hash": token_hash},
            )
            yield session
    finally:
        session.close()
