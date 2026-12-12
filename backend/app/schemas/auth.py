"""Pydantic v2 request and response schemas for Phase 3 IAM endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)
    firm_identifier: str | None = Field(default=None, max_length=64)
    remember_me: bool = False


class AuthSessionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    authenticated: bool
    mfa_required: bool
    user_id: uuid.UUID
    email: str
    full_name: str
    active_firm_id: uuid.UUID | None = None
    active_firm_code: str | None = None
    active_role_code: str | None = None
    csrf_token: str
    expires_at: datetime


class CurrentUserResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    email: str
    full_name: str
    email_verified: bool
    mfa_enabled: bool
    mfa_verified: bool
    active_firm_id: uuid.UUID | None = None
    active_role_code: str | None = None


class MembershipItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    membership_id: uuid.UUID
    firm_id: uuid.UUID
    firm_code: str
    firm_legal_name: str
    firm_status: str
    membership_status: str
    role_id: uuid.UUID
    role_code: str
    role_name: str


class FirmContextSelectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    firm_id: uuid.UUID


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


class PasswordResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)


class PasswordResetConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=16, max_length=256)
    new_password: str = Field(min_length=12, max_length=128)


class EmailVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=16, max_length=256)


class SessionSummaryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: uuid.UUID
    active_firm_id: uuid.UUID | None
    mfa_verified: bool
    is_current: bool
    user_agent: str | None
    last_seen_at: datetime
    idle_expires_at: datetime
    absolute_expires_at: datetime
    created_at: datetime


class MfaEnrollmentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provisioning_uri: str
    shared_secret: str
    issuer: str


class MfaCodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=6, max_length=16)


class MfaEnrollmentConfirmResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mfa_enabled: bool
    recovery_codes: list[str]


class MfaRecoverRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recovery_code: str = Field(min_length=8, max_length=32)


class MfaDisableRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=128)
    totp_code: str = Field(min_length=6, max_length=16)


class SecurityStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    email_verified: bool
    email_verified_at: datetime | None
    mfa_enabled: bool
    mfa_methods: list[str]
    recovery_codes_remaining: int
    password_changed_at: datetime | None
    active_sessions_count: int
    webauthn_supported: bool


class InviteMemberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)
    role_id: uuid.UUID


class InvitationCreatedResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    invitation_id: uuid.UUID
    firm_id: uuid.UUID
    email: str
    role_id: uuid.UUID
    status: str
    expires_at: datetime


class AcceptInvitationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=16, max_length=256)
    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    password: str | None = Field(default=None, min_length=12, max_length=128)


class InvitationAcceptedResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    firm_id: uuid.UUID
    membership_id: uuid.UUID


class AssignRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_id: uuid.UUID


class CreateCustomRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=2, max_length=128)
    description: str | None = Field(default=None, max_length=500)


class RoleResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    firm_id: uuid.UUID | None
    code: str
    name: str
    is_system: bool


class RolePermissionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    permission_code: str = Field(min_length=3, max_length=100)


class ActionStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    message: str
