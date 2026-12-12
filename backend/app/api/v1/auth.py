"""Versioned /api/v1/auth endpoints for authentication, sessions, MFA, and IAM governance."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.dependencies import (
    get_app_settings,
    get_auth_service,
    get_authorization_service,
    get_current_auth,
    get_mfa_challenge_auth,
    get_mfa_service,
    require_permission,
)
from app.core.config import AppSettings
from app.core.exceptions import NotFoundError
from app.security.network import extract_client_ip
from app.schemas.auth import (
    AcceptInvitationRequest,
    ActionStatusResponse,
    AssignRoleRequest,
    AuthSessionResponse,
    CreateCustomRoleRequest,
    CurrentUserResponse,
    EmailVerifyRequest,
    FirmContextSelectRequest,
    InvitationAcceptedResponse,
    InvitationCreatedResponse,
    InviteMemberRequest,
    LoginRequest,
    MembershipItemResponse,
    MfaCodeRequest,
    MfaDisableRequest,
    MfaEnrollmentConfirmResponse,
    MfaEnrollmentResponse,
    MfaRecoverRequest,
    PasswordChangeRequest,
    PasswordResetConfirmRequest,
    PasswordResetRequest,
    RolePermissionRequest,
    RoleResponse,
    SecurityStatusResponse,
    SessionSummaryResponse,
)
from app.schemas.common import ApiEnvelope
from app.services.auth_service import AuthContext, AuthService, LoginOutcome
from app.services.authorization_service import AuthorizationService
from app.services.mfa_service import MfaService

router = APIRouter(prefix="/auth", tags=["Authentication & IAM"])


def _set_session_cookies(
    response: Response, settings: AppSettings, outcome: LoginOutcome
) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=outcome.raw_session_token,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        path="/",
    )
    response.set_cookie(
        key=settings.session_csrf_cookie_name,
        value=outcome.raw_csrf_token,
        httponly=False,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        path="/",
    )


def _clear_session_cookies(response: Response, settings: AppSettings) -> None:
    response.delete_cookie(key=settings.session_cookie_name, path="/")
    response.delete_cookie(key=settings.session_csrf_cookie_name, path="/")


def _session_response(outcome: LoginOutcome) -> AuthSessionResponse:
    return AuthSessionResponse(
        authenticated=not outcome.mfa_required,
        mfa_required=outcome.mfa_required,
        user_id=outcome.user_id,
        email=outcome.email,
        full_name=outcome.full_name,
        active_firm_id=outcome.active_firm_id,
        active_firm_code=outcome.active_firm_code,
        active_role_code=outcome.active_role_code,
        csrf_token=outcome.raw_csrf_token,
        expires_at=outcome.expires_at,
    )


@router.post(
    "/login",
    response_model=ApiEnvelope[AuthSessionResponse],
    status_code=status.HTTP_200_OK,
    summary="Authenticate with email and password",
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    auth_service: AuthService = Depends(get_auth_service),
    settings: AppSettings = Depends(get_app_settings),
) -> ApiEnvelope[AuthSessionResponse]:
    client_ip = extract_client_ip(request, settings.parsed_trusted_proxies())
    user_agent = request.headers.get("User-Agent")
    outcome = auth_service.login(
        email=payload.email,
        password=payload.password,
        firm_identifier=payload.firm_identifier,
        remember_me=payload.remember_me,
        client_ip=client_ip,
        user_agent=user_agent,
    )
    _set_session_cookies(response, settings, outcome)
    return ApiEnvelope(data=_session_response(outcome))


@router.post(
    "/logout",
    response_model=ApiEnvelope[ActionStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Terminate current session",
)
def logout(
    response: Response,
    ctx: AuthContext = Depends(get_mfa_challenge_auth),
    auth_service: AuthService = Depends(get_auth_service),
    settings: AppSettings = Depends(get_app_settings),
) -> ApiEnvelope[ActionStatusResponse]:
    auth_service.logout(ctx)
    _clear_session_cookies(response, settings)
    return ApiEnvelope(
        data=ActionStatusResponse(status="ok", message="Signed out successfully")
    )


@router.get(
    "/me",
    response_model=ApiEnvelope[CurrentUserResponse],
    status_code=status.HTTP_200_OK,
    summary="Get current authenticated user and firm context",
)
def get_me(
    ctx: AuthContext = Depends(get_current_auth),
) -> ApiEnvelope[CurrentUserResponse]:
    return ApiEnvelope(
        data=CurrentUserResponse(
            user_id=ctx.user_id,
            email=ctx.email,
            full_name=ctx.full_name,
            email_verified=ctx.email_verified,
            mfa_enabled=ctx.mfa_enabled,
            mfa_verified=ctx.mfa_verified,
            active_firm_id=ctx.active_firm_id,
            active_role_code=ctx.active_role_code,
        )
    )


@router.get(
    "/memberships",
    response_model=ApiEnvelope[list[MembershipItemResponse]],
    status_code=status.HTTP_200_OK,
    summary="List firm memberships for the authenticated user",
)
def list_memberships(
    ctx: AuthContext = Depends(get_current_auth),
    auth_service: AuthService = Depends(get_auth_service),
) -> ApiEnvelope[list[MembershipItemResponse]]:
    rows = auth_service.list_memberships(ctx)
    return ApiEnvelope(
        data=[
            MembershipItemResponse(
                membership_id=r.membership_id,
                firm_id=r.firm_id,
                firm_code=r.firm_code,
                firm_legal_name=r.firm_legal_name,
                firm_status=r.firm_status,
                membership_status=r.membership_status,
                role_id=r.role_id,
                role_code=r.role_code,
                role_name=r.role_name,
            )
            for r in rows
        ]
    )


@router.post(
    "/firm-context",
    response_model=ApiEnvelope[AuthSessionResponse],
    status_code=status.HTTP_200_OK,
    summary="Select active firm context and rotate session identifier",
)
def select_firm_context(
    payload: FirmContextSelectRequest,
    response: Response,
    ctx: AuthContext = Depends(get_current_auth),
    auth_service: AuthService = Depends(get_auth_service),
    settings: AppSettings = Depends(get_app_settings),
) -> ApiEnvelope[AuthSessionResponse]:
    outcome = auth_service.select_firm_context(ctx, firm_id=payload.firm_id)
    _set_session_cookies(response, settings, outcome)
    return ApiEnvelope(data=_session_response(outcome))


@router.post(
    "/password/change",
    response_model=ApiEnvelope[AuthSessionResponse],
    status_code=status.HTTP_200_OK,
    summary="Change password and revoke other active sessions",
)
def change_password(
    payload: PasswordChangeRequest,
    response: Response,
    ctx: AuthContext = Depends(get_current_auth),
    auth_service: AuthService = Depends(get_auth_service),
    settings: AppSettings = Depends(get_app_settings),
) -> ApiEnvelope[AuthSessionResponse]:
    outcome = auth_service.change_password(
        ctx,
        current_password=payload.current_password,
        new_password=payload.new_password,
    )
    _set_session_cookies(response, settings, outcome)
    return ApiEnvelope(data=_session_response(outcome))


@router.post(
    "/password/reset-request",
    response_model=ApiEnvelope[ActionStatusResponse],
    status_code=status.HTTP_202_ACCEPTED,
    summary="Initiate password reset without enumerating account existence",
)
def request_password_reset(
    payload: PasswordResetRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),
    settings: AppSettings = Depends(get_app_settings),
) -> ApiEnvelope[ActionStatusResponse]:
    client_ip = extract_client_ip(request, settings.parsed_trusted_proxies())
    auth_service.request_password_reset(email=payload.email, client_ip=client_ip)
    return ApiEnvelope(
        data=ActionStatusResponse(
            status="accepted",
            message="If the account is eligible, password reset instructions have been issued",
        )
    )


@router.post(
    "/password/reset-confirm",
    response_model=ApiEnvelope[ActionStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Complete password reset using single-use token and revoke all sessions",
)
def confirm_password_reset(
    payload: PasswordResetConfirmRequest,
    auth_service: AuthService = Depends(get_auth_service),
) -> ApiEnvelope[ActionStatusResponse]:
    auth_service.complete_password_reset(
        token=payload.token, new_password=payload.new_password
    )
    return ApiEnvelope(
        data=ActionStatusResponse(
            status="ok",
            message="Password has been reset and existing sessions invalidated",
        )
    )


@router.post(
    "/email/verify",
    response_model=ApiEnvelope[ActionStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Verify account email using single-use verification token",
)
def verify_email(
    payload: EmailVerifyRequest,
    auth_service: AuthService = Depends(get_auth_service),
) -> ApiEnvelope[ActionStatusResponse]:
    auth_service.verify_email(token=payload.token)
    return ApiEnvelope(
        data=ActionStatusResponse(status="ok", message="Email verified successfully")
    )


@router.get(
    "/sessions",
    response_model=ApiEnvelope[list[SessionSummaryResponse]],
    status_code=status.HTTP_200_OK,
    summary="List active sessions for current user",
)
def list_sessions(
    ctx: AuthContext = Depends(get_current_auth),
    auth_service: AuthService = Depends(get_auth_service),
) -> ApiEnvelope[list[SessionSummaryResponse]]:
    rows = auth_service.list_sessions(ctx)
    return ApiEnvelope(data=[SessionSummaryResponse(**r) for r in rows])


@router.delete(
    "/sessions/{session_id}",
    response_model=ApiEnvelope[ActionStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Revoke a specific session belonging to the current user",
)
def revoke_session(
    session_id: uuid.UUID,
    response: Response,
    ctx: AuthContext = Depends(get_current_auth),
    auth_service: AuthService = Depends(get_auth_service),
    settings: AppSettings = Depends(get_app_settings),
) -> ApiEnvelope[ActionStatusResponse]:
    revoked = auth_service.revoke_session(ctx, target_session_id=session_id)
    if not revoked:
        raise NotFoundError("Active session not found")
    if session_id == ctx.session_id:
        _clear_session_cookies(response, settings)
    return ApiEnvelope(
        data=ActionStatusResponse(status="ok", message="Session revoked")
    )


@router.post(
    "/mfa/enroll",
    response_model=ApiEnvelope[MfaEnrollmentResponse],
    status_code=status.HTTP_200_OK,
    summary="Begin TOTP MFA enrollment (returns secret once for authenticator setup)",
)
def begin_mfa_enrollment(
    ctx: AuthContext = Depends(get_current_auth),
    mfa_service: MfaService = Depends(get_mfa_service),
) -> ApiEnvelope[MfaEnrollmentResponse]:
    init = mfa_service.begin_enrollment(ctx)
    return ApiEnvelope(
        data=MfaEnrollmentResponse(
            provisioning_uri=init.provisioning_uri,
            shared_secret=init.shared_secret,
            issuer=init.issuer,
        )
    )


@router.post(
    "/mfa/enroll/confirm",
    response_model=ApiEnvelope[MfaEnrollmentConfirmResponse],
    status_code=status.HTTP_200_OK,
    summary="Confirm TOTP enrollment and issue single-use recovery codes once",
)
def confirm_mfa_enrollment(
    payload: MfaCodeRequest,
    ctx: AuthContext = Depends(get_current_auth),
    mfa_service: MfaService = Depends(get_mfa_service),
) -> ApiEnvelope[MfaEnrollmentConfirmResponse]:
    codes = mfa_service.confirm_enrollment(ctx, code=payload.code)
    return ApiEnvelope(
        data=MfaEnrollmentConfirmResponse(mfa_enabled=True, recovery_codes=codes)
    )


@router.post(
    "/mfa/verify",
    response_model=ApiEnvelope[AuthSessionResponse],
    status_code=status.HTTP_200_OK,
    summary="Verify TOTP MFA challenge and promote session",
)
def verify_mfa_challenge(
    payload: MfaCodeRequest,
    response: Response,
    ctx: AuthContext = Depends(get_mfa_challenge_auth),
    mfa_service: MfaService = Depends(get_mfa_service),
    settings: AppSettings = Depends(get_app_settings),
) -> ApiEnvelope[AuthSessionResponse]:
    outcome = mfa_service.verify_challenge(ctx, code=payload.code)
    _set_session_cookies(response, settings, outcome)
    return ApiEnvelope(data=_session_response(outcome))


@router.post(
    "/mfa/recover",
    response_model=ApiEnvelope[AuthSessionResponse],
    status_code=status.HTTP_200_OK,
    summary="Consume single-use recovery code to complete MFA challenge",
)
def recover_mfa(
    payload: MfaRecoverRequest,
    response: Response,
    ctx: AuthContext = Depends(get_mfa_challenge_auth),
    mfa_service: MfaService = Depends(get_mfa_service),
    settings: AppSettings = Depends(get_app_settings),
) -> ApiEnvelope[AuthSessionResponse]:
    outcome = mfa_service.recover_with_code(ctx, recovery_code=payload.recovery_code)
    _set_session_cookies(response, settings, outcome)
    return ApiEnvelope(data=_session_response(outcome))


@router.post(
    "/mfa/disable",
    response_model=ApiEnvelope[ActionStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Disable TOTP MFA after password and TOTP confirmation",
)
def disable_mfa(
    payload: MfaDisableRequest,
    ctx: AuthContext = Depends(get_current_auth),
    mfa_service: MfaService = Depends(get_mfa_service),
) -> ApiEnvelope[ActionStatusResponse]:
    mfa_service.disable_mfa(
        ctx,
        current_password=payload.current_password,
        totp_code=payload.totp_code,
    )
    return ApiEnvelope(
        data=ActionStatusResponse(status="ok", message="MFA disabled")
    )


@router.get(
    "/security-status",
    response_model=ApiEnvelope[SecurityStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Get account security posture (MFA, verification, active sessions)",
)
def get_security_status(
    ctx: AuthContext = Depends(get_current_auth),
    mfa_service: MfaService = Depends(get_mfa_service),
) -> ApiEnvelope[SecurityStatusResponse]:
    status_data = mfa_service.get_security_status(ctx)
    return ApiEnvelope(data=SecurityStatusResponse(**status_data))


# --- IAM Governance & Provisioning Endpoints ---


@router.post(
    "/invitations",
    response_model=ApiEnvelope[InvitationCreatedResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Invite a user into the active firm with an explicit role",
)
def invite_member(
    payload: InviteMemberRequest,
    ctx: AuthContext = Depends(require_permission("users:manage")),
    authz_service: AuthorizationService = Depends(get_authorization_service),
) -> ApiEnvelope[InvitationCreatedResponse]:
    inv, _ = authz_service.invite_member(
        ctx, email=payload.email, role_id=payload.role_id
    )
    return ApiEnvelope(
        data=InvitationCreatedResponse(
            invitation_id=inv.id,
            firm_id=inv.firm_id,
            email=inv.email,
            role_id=inv.role_id,
            status=inv.status,
            expires_at=inv.expires_at,
        )
    )


@router.post(
    "/invitations/accept",
    response_model=ApiEnvelope[InvitationAcceptedResponse],
    status_code=status.HTTP_200_OK,
    summary="Accept firm administrator invitation and register or link user",
)
def accept_invitation(
    payload: AcceptInvitationRequest,
    authz_service: AuthorizationService = Depends(get_authorization_service),
) -> ApiEnvelope[InvitationAcceptedResponse]:
    user_id, firm_id, membership_id = authz_service.accept_invitation(
        token=payload.token,
        full_name=payload.full_name,
        password=payload.password,
    )
    return ApiEnvelope(
        data=InvitationAcceptedResponse(
            user_id=user_id, firm_id=firm_id, membership_id=membership_id
        )
    )


@router.patch(
    "/memberships/{membership_id}/role",
    response_model=ApiEnvelope[ActionStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Assign a new role to a firm membership",
)
def assign_membership_role(
    membership_id: uuid.UUID,
    payload: AssignRoleRequest,
    ctx: AuthContext = Depends(require_permission("users:manage")),
    authz_service: AuthorizationService = Depends(get_authorization_service),
) -> ApiEnvelope[ActionStatusResponse]:
    authz_service.assign_membership_role(
        ctx, membership_id=membership_id, new_role_id=payload.role_id
    )
    return ApiEnvelope(
        data=ActionStatusResponse(status="ok", message="Membership role updated")
    )


@router.post(
    "/memberships/{membership_id}/revoke",
    response_model=ApiEnvelope[ActionStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Revoke a firm membership and terminate active firm sessions",
)
def revoke_membership(
    membership_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("users:manage")),
    authz_service: AuthorizationService = Depends(get_authorization_service),
) -> ApiEnvelope[ActionStatusResponse]:
    authz_service.revoke_membership(ctx, membership_id=membership_id)
    return ApiEnvelope(
        data=ActionStatusResponse(status="ok", message="Membership revoked")
    )


@router.post(
    "/roles",
    response_model=ApiEnvelope[RoleResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create a firm-scoped custom role",
)
def create_custom_role(
    payload: CreateCustomRoleRequest,
    ctx: AuthContext = Depends(require_permission("users:manage")),
    authz_service: AuthorizationService = Depends(get_authorization_service),
) -> ApiEnvelope[RoleResponse]:
    role = authz_service.create_custom_role(
        ctx, code=payload.code, name=payload.name, description=payload.description
    )
    return ApiEnvelope(
        data=RoleResponse(
            id=role.id,
            firm_id=role.firm_id,
            code=role.code,
            name=role.name,
            is_system=role.is_system,
        )
    )


@router.post(
    "/roles/{role_id}/permissions",
    response_model=ApiEnvelope[ActionStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Assign a permission to a firm custom role",
)
def grant_role_permission(
    role_id: uuid.UUID,
    payload: RolePermissionRequest,
    ctx: AuthContext = Depends(require_permission("users:manage")),
    authz_service: AuthorizationService = Depends(get_authorization_service),
) -> ApiEnvelope[ActionStatusResponse]:
    authz_service.grant_role_permission(
        ctx, role_id=role_id, permission_code=payload.permission_code
    )
    return ApiEnvelope(
        data=ActionStatusResponse(status="ok", message="Permission granted to role")
    )


@router.delete(
    "/roles/{role_id}/permissions/{permission_code}",
    response_model=ApiEnvelope[ActionStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Revoke a permission from a firm custom role",
)
def revoke_role_permission(
    role_id: uuid.UUID,
    permission_code: str,
    ctx: AuthContext = Depends(require_permission("users:manage")),
    authz_service: AuthorizationService = Depends(get_authorization_service),
) -> ApiEnvelope[ActionStatusResponse]:
    authz_service.revoke_role_permission(
        ctx, role_id=role_id, permission_code=permission_code
    )
    return ApiEnvelope(
        data=ActionStatusResponse(status="ok", message="Permission revoked from role")
    )


@router.post(
    "/users/{user_id}/suspend",
    response_model=ApiEnvelope[ActionStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Suspend a single-firm user account and terminate sessions",
)
def suspend_user(
    user_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("users:manage")),
    authz_service: AuthorizationService = Depends(get_authorization_service),
) -> ApiEnvelope[ActionStatusResponse]:
    authz_service.suspend_user(ctx, target_user_id=user_id)
    return ApiEnvelope(
        data=ActionStatusResponse(status="ok", message="User account suspended")
    )


@router.post(
    "/users/{user_id}/reactivate",
    response_model=ApiEnvelope[ActionStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Reactivate a suspended user account",
)
def reactivate_user(
    user_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("users:manage")),
    authz_service: AuthorizationService = Depends(get_authorization_service),
) -> ApiEnvelope[ActionStatusResponse]:
    authz_service.reactivate_user(ctx, target_user_id=user_id)
    return ApiEnvelope(
        data=ActionStatusResponse(status="ok", message="User account reactivated")
    )


@router.post(
    "/users/{user_id}/deactivate",
    response_model=ApiEnvelope[ActionStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Permanently deactivate a single-firm user account",
)
def deactivate_user(
    user_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("users:manage")),
    authz_service: AuthorizationService = Depends(get_authorization_service),
) -> ApiEnvelope[ActionStatusResponse]:
    authz_service.deactivate_user(ctx, target_user_id=user_id)
    return ApiEnvelope(
        data=ActionStatusResponse(status="ok", message="User account deactivated")
    )


@router.post(
    "/users/{user_id}/sessions/revoke",
    response_model=ApiEnvelope[ActionStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Administrator-initiated termination of a member's active firm sessions",
)
def admin_revoke_user_sessions(
    user_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("users:manage")),
    authz_service: AuthorizationService = Depends(get_authorization_service),
) -> ApiEnvelope[ActionStatusResponse]:
    count = authz_service.admin_revoke_user_sessions(ctx, target_user_id=user_id)
    return ApiEnvelope(
        data=ActionStatusResponse(
            status="ok", message=f"Revoked {count} active firm session(s)"
        )
    )
