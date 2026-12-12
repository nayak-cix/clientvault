"""Domains 1-3: Firms (Tenants), Users, Memberships, Roles, and Permissions."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utc_now


class Firm(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tenant root representing an accounting or bookkeeping firm."""

    __tablename__ = "firms"
    __table_args__ = (
        CheckConstraint("base_currency ~ '^[A-Z]{3}$'", name="base_currency_iso4217"),
        CheckConstraint(
            "status IN ('active', 'suspended', 'offboarding', 'archived')",
            name="status_valid",
        ),
        CheckConstraint(
            "deployment_mode IN ('local_docker', 'dedicated_vpc', 'managed_cloud')",
            name="deployment_mode_valid",
        ),
    )

    firm_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    base_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    deployment_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="local_docker"
    )


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Authenticated individual identity; tenant access is granted via FirmMembership."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("position('@' in email) > 1", name="email_format"),
        CheckConstraint(
            "password_algo IN ('argon2id', 'argon2id-v2')",
            name="password_algo_valid",
        ),
        CheckConstraint(
            "status IN ('active', 'locked', 'disabled', 'pending_verification')",
            name="status_valid",
        ),
    )

    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    password_algo: Mapped[str] = mapped_column(
        String(32), nullable=False, default="argon2id"
    )
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    email_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    failed_login_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    locked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    password_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    suspended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deactivated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Role(UUIDPrimaryKeyMixin, Base):
    """System baseline or tenant-scoped RBAC role."""

    __tablename__ = "roles"
    __table_args__ = (
        Index(
            "uq_roles_system_code",
            "code",
            unique=True,
            postgresql_where=text("firm_id IS NULL"),
        ),
        Index(
            "uq_roles_firm_code",
            "firm_id",
            "code",
            unique=True,
            postgresql_where=text("firm_id IS NOT NULL"),
        ),
    )

    firm_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("firms.id", ondelete="RESTRICT"),
        nullable=True,
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=text("timezone('UTC', now())"),
    )


class Permission(UUIDPrimaryKeyMixin, Base):
    """Atomic least-privilege capability token."""

    __tablename__ = "permissions"

    code: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    domain: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)


class RolePermission(Base):
    """Join table binding permissions to roles."""

    __tablename__ = "role_permissions"

    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    permission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("permissions.id", ondelete="CASCADE"),
        primary_key=True,
    )


class FirmMembership(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Links a User to a Firm with an explicit Role; enforces tenant isolation."""

    __tablename__ = "firm_memberships"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        UniqueConstraint("firm_id", "user_id", name="firm_id_user_id"),
        CheckConstraint(
            "status IN ('invited', 'active', 'suspended', 'revoked')",
            name="status_valid",
        ),
        Index("ix_firm_memberships_firm_status", "firm_id", "status"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("firms.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    invited_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    joined_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
