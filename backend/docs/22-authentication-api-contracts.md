# Authentication API Contracts & Frontend Integration Boundary (Phase 3)

All authentication endpoints are mounted under `/api/v1/auth` and use the standard `ApiEnvelope[T]` and `ErrorResponse` envelopes defined in Phase 2 (`backend/app/schemas/auth.py`).

## 1. Endpoint Summary

| Method | Path | Auth / CSRF | Description |
|---|---|---|---|
| `POST` | `/api/v1/auth/login` | Public (Rate-limited) | Authenticate with `email`, `password`, optional `firm_identifier`, `remember_me`. Sets `cv_session` (`HttpOnly`) & `cv_csrf` cookies. |
| `POST` | `/api/v1/auth/logout` | Session (allows `mfa_pending`) + CSRF | Revokes current session and clears cookies. |
| `GET` | `/api/v1/auth/me` | Authenticated | Returns `user_id`, `email`, `full_name`, `email_verified`, `mfa_enabled`, `mfa_verified`, `active_firm_id`, `active_role_code`. |
| `GET` | `/api/v1/auth/memberships` | Authenticated | Lists firms and roles where the user holds membership. |
| `POST` | `/api/v1/auth/firm-context` | Authenticated + CSRF | Binds `firm_id` and rotates session/CSRF tokens. |
| `POST` | `/api/v1/auth/password/change` | Authenticated + CSRF | Verifies current password, updates Argon2id hash, revokes other sessions, rotates current. |
| `POST` | `/api/v1/auth/password/reset-request` | Public (Rate-limited) | Returns `202 Accepted` uniformly (enumeration-resistant). |
| `POST` | `/api/v1/auth/password/reset-confirm` | Public | Consumes single-use reset token, resets password, revokes all sessions. |
| `POST` | `/api/v1/auth/email/verify` | Public | Consumes single-use verification token and activates account. |
| `GET` | `/api/v1/auth/sessions` | Authenticated | Lists active sessions for current user. |
| `DELETE` | `/api/v1/auth/sessions/{session_id}` | Authenticated + CSRF | Revokes a specific user session. |
| `POST` | `/api/v1/auth/mfa/enroll` | Authenticated + CSRF | Generates encrypted pending TOTP secret; returns URI + secret once. |
| `POST` | `/api/v1/auth/mfa/enroll/confirm` | Authenticated + CSRF | Confirms TOTP and returns 10 single-use recovery codes once. |
| `POST` | `/api/v1/auth/mfa/verify` | `mfa_pending` Session + CSRF | Verifies TOTP challenge and rotates session to full auth. |
| `POST` | `/api/v1/auth/mfa/recover` | `mfa_pending` Session + CSRF | Consumes single-use recovery code and rotates session. |
| `POST` | `/api/v1/auth/mfa/disable` | Authenticated + CSRF | Disables MFA after verifying password + TOTP code. |
| `GET` | `/api/v1/auth/security-status` | Authenticated | Returns verification, MFA, recovery code count, and session count. |
| `POST` | `/api/v1/auth/invitations` | `users:manage` + CSRF | Invites a user email with `role_id` into active firm. |
| `POST` | `/api/v1/auth/invitations/accept` | Public | Accepts invitation token and creates/links user + membership. |
| `PATCH` | `/api/v1/auth/memberships/{id}/role` | `users:manage` + CSRF | Updates member role (subject to anti-escalation checks). |
| `POST` | `/api/v1/auth/memberships/{id}/revoke` | `users:manage` + CSRF | Revokes membership and terminates active firm sessions. |
| `POST` | `/api/v1/auth/roles` | `users:manage` + CSRF | Creates a firm-scoped custom role. |
| `POST` | `/api/v1/auth/roles/{id}/permissions` | `users:manage` + CSRF | Grants permission to a firm custom role. |
| `DELETE` | `/api/v1/auth/roles/{id}/permissions/{code}` | `users:manage` + CSRF | Revokes permission from a firm custom role. |
| `POST` | `/api/v1/auth/users/{id}/suspend` | `users:manage` + CSRF | Suspends single-firm user and revokes sessions. |
| `POST` | `/api/v1/auth/users/{id}/reactivate` | `users:manage` + CSRF | Reactivates suspended user. |
| `POST` | `/api/v1/auth/users/{id}/deactivate` | `users:manage` + CSRF | Permanently deactivates single-firm user and revokes sessions. |
| `POST` | `/api/v1/auth/users/{id}/sessions/revoke` | `users:manage` + CSRF | Terminates member's active firm sessions. |

## 2. Frontend Integration Boundary (`FirmLogin`)

In [PortalShell.tsx](file:///home/rajanya/ADMIN/Projects/clientvault/components/clientvault-portal/PortalShell.tsx), `FirmLogin` collects `firmId`, `email`, `password`, and `remember` (`Keep me signed in`). When connecting the Next.js frontend in a later UI integration pass:
1. Submit `POST /api/v1/auth/login` with `credentials: "include"` and JSON body `{ email, password, firm_identifier: firmId, remember_me: remember }`.
2. Store the returned `csrf_token` (or read `cv_csrf` cookie) and send it as `X-CSRF-Token` on all state-changing requests (`POST`/`PUT`/`PATCH`/`DELETE`).
3. If `data.mfa_required === true`, prompt for TOTP / recovery code and submit `POST /api/v1/auth/mfa/verify` or `/api/v1/auth/mfa/recover` before routing to `/dashboard`.
4. Existing frontend routes (`/firm-access`, `/dashboard`, marketing pages) remain untouched in Phase 3.
