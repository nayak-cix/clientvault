# Identity and Authentication Architecture (Phase 3)

## 1. Architectural Separation

Phase 3 implements a modular Identity and Access Management (IAM) layer built on the Phase 1 database schema and Phase 2 FastAPI/DI foundation, separating concerns across distinct modules:

- **Identity & Credential Primitives (`backend/app/security/`)**:
  - `passwords.py`: Argon2id hashing/verification (`PasswordHasherService`), length-based policy checks, and `CompromisedPasswordChecker` abstraction.
  - `tokens.py`: Cryptographically random opaque tokens (`secrets.token_urlsafe`), SHA-256 hashing (`hash_token`), constant-time equality (`hmac.compare_digest`), HMAC-SHA256 IP hashing (`hash_ip`), and AES-256-GCM + HKDF-SHA256 `SecretBox`.
  - `mfa.py`: RFC 6238 TOTP (`TotpService`) and single-use recovery codes (`RecoveryCodeService`).
  - `rate_limit.py`: Sliding-window `HybridRateLimiter` (Redis-backed when configured, thread-safe in-memory in `development`/`test`, fail-closed in `staging`/`production` if required Redis is missing/down).
  - `notifications.py`: `EmailNotificationProvider` abstraction (`LoggingNullEmailProvider`, `InMemoryEmailProvider`).
  - `audit.py`: `AuditService` writing SHA-256 hash-chained `audit_events` inside `tenant_session()` and append-only global `security_events`.
- **Persistence (`backend/app/repositories/iam.py`)**: `UserRepository`, `SessionRepository`, `AuthTokenRepository`, `MfaRepository`, `InvitationRepository`, and `RbacRepository`.
- **Business & Governance Services (`backend/app/services/`)**: `AuthService`, `MfaService`, and `AuthorizationService`.
- **API & DI Boundary (`backend/app/api/v1/auth.py`, `backend/app/api/dependencies/container.py`)**: Thin HTTP controllers delegating strictly to services and enforcing cookie + CSRF validation.

## 2. Account Provisioning & Lifecycle

Unrestricted public self-registration is intentionally prohibited. Accounts enter the system via **administrator invitation**:

1. **Invitation (`invite_member`)**: A `users:manage`-authorized firm administrator invites an email address with an explicit `role_id` (validated against privilege escalation and cross-firm role ownership). A 256-bit opaque token is generated, its SHA-256 hash is stored in `firm_invitations` (under `FORCE ROW LEVEL SECURITY`), and the raw token is passed to `EmailNotificationProvider`.
2. **Acceptance (`accept_invitation`)**: The server resolves the hashed token via transaction-local `invitation_token_session()`, creates or links the global `User` identity, marks the invitation `accepted` atomically, and inserts an active `FirmMembership` inside `tenant_session(firm_id)`.
3. **Email Verification (`issue_email_verification` / `verify_email`)**: Uses single-use, time-limited hashed tokens (`user_auth_tokens`, `token_purpose='email_verification'`) to transition `pending_verification -> active` and set `email_verified_at`.
4. **Multi-Firm Identity Separation**: `users` remain global identities; `firm_memberships` bind a user to each firm with an independent `role_id` and `status`.
5. **Lifecycle Controls**: Single-firm users support `suspend_user`, `reactivate_user`, and irreversible `deactivate_user` (multi-firm users are protected from cross-firm DoS by requiring `revoke_membership` at the firm boundary instead).

## 3. Database Migration (`20261212_0003_phase3_iam_tables.py`)

Extends `users` with `email_verified_at`, `failed_login_attempts`, `locked_until`, `password_changed_at`, `suspended_at`, and `deactivated_at`, and adds:
- `user_sessions` (opaque SHA-256 session tokens, CSRF hashes, firm/membership composite FK, idle & absolute expiry)
- `firm_invitations` (protected by `FORCE ROW LEVEL SECURITY`)
- `user_auth_tokens` (single-use hashed verification & reset tokens)
- `user_mfa_configs` & `user_mfa_recovery_codes` (AES-256-GCM encrypted TOTP secrets & hashed single-use recovery codes)
- `security_events` (append-only global security log protected by `trg_security_events_immutable`)
- `role_permissions` (`ENABLE` + `FORCE ROW LEVEL SECURITY` allowing runtime modification of firm custom roles only)
