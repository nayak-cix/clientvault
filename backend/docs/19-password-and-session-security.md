# Password and Session Security (Phase 3)

## 1. Password Security (`backend/app/security/passwords.py`)

- **Algorithm**: Argon2id (`argon2-cffi==23.1.0`, `argon2.Type.ID`) with unique 16-byte random salts and 32-byte digests.
- **Configurable Parameters (`AppSettings`)**: Default `time_cost=3`, `memory_cost_kib=65536` (64 MiB), `parallelism=4`. `needs_rehash()` upgrades stored hashes automatically on login if parameters increase.
- **Timing Attack Mitigation**: Unknown-email logins execute `verify_dummy()` against a precomputed Argon2id hash so response timing matches real-user verification work.
- **Policy**: Minimum 12 characters, maximum 128 characters, non-whitespace, plus optional `CompromisedPasswordChecker` screening (`CLIENTVAULT_COMPROMISED_PASSWORD_CHECK_ENABLED`) without arbitrary character-class complexity torture rules.
- **Password Change & Reset**:
  - `change_password()` verifies the current password, updates the Argon2id hash, revokes all *other* user sessions, and rotates the active session token.
  - `request_password_reset()` returns `202 Accepted` uniformly regardless of account existence (enumeration-resistant) and dispatches a single-use token (30-minute default TTL; only SHA-256 hash persisted in `user_auth_tokens`).
  - `complete_password_reset()` atomically consumes the reset token (`WHERE consumed_at IS NULL AND expires_at > now()`), updates the password, clears lockout counters, and revokes **all** active sessions for the user.

## 2. Session Architecture Decision: Opaque Server-Side Sessions

- **Decision**: Use **opaque server-side sessions** stored in PostgreSQL (`user_sessions`) and delivered via `HttpOnly` cookies rather than stateless JWT access/refresh tokens.
- **Rationale**:
  1. Immediate revocation on logout, password reset, membership revocation, account suspension, and admin termination without waiting for JWT TTL expiry or maintaining JWT blacklists.
  2. Clean atomic rotation (`SessionRepository.rotate_session_tokens()`) on authentication, MFA step-up, firm-context selection, and password change to prevent session fixation.
  3. Zero exposure of user/firm claims or token signing keys in client-accessible storage.
- **Cookie & CSRF Controls**:
  - `cv_session`: `HttpOnly=True`, `SameSite=lax` (configurable `lax`/`strict`), `Secure` required `True` in `staging`/`production`. Stores 256-bit random token; PostgreSQL stores only `SHA-256(token)`.
  - `cv_csrf`: Paired random CSRF token (`SHA-256` hash stored in `user_sessions.csrf_token_hash`), validated in constant time via `X-CSRF-Token` header on all authenticated `POST`/`PUT`/`PATCH`/`DELETE` requests.
- **Expiration & Persistence**:
  - Dual enforcement of sliding `idle_expires_at` (default 30 min) and hard `absolute_expires_at` (12 hours default, or `session_remember_absolute_hours=168` hours when `remember_me=True`).
  - Sliding idle renewals on active requests and firm-context rotations are strictly capped at `absolute_expires_at` (`min(new_idle, absolute_expires_at)`).
  - Expired or inactive sessions detected in `AuthService.authenticate_session()` commit `revoked_at` and `revocation_reason = 'expired'` (or `'account_inactive'`) before raising `AuthenticationError` so audit/revocation state is persisted rather than rolled back.
- **Privacy Minimization**: Client IP is extracted safely via `extract_client_ip()` and stored only as an HMAC-SHA256 digest (`ip_hash`); `user_agent` is truncated to 255 characters; raw session tokens are never logged.
