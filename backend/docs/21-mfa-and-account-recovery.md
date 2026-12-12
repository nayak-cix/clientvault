# Multi-Factor Authentication and Account Recovery (Phase 3)

## 1. Implemented MFA Mechanisms

ClientVault Phase 3 implements **RFC 6238 TOTP (6-digit, 30-second interval)** and **single-use recovery codes** (`backend/app/security/mfa.py`, `backend/app/services/mfa_service.py`).

### Enrollment & Encryption at Rest
1. `POST /api/v1/auth/mfa/enroll` generates a 160-bit Base32 TOTP secret and encrypts it using `SecretBox` (**AES-256-GCM** with random 96-bit nonces and HKDF-SHA256 key derivation bound via AAD `key_id:user_id`).
2. The enrollment record is saved in `user_mfa_configs` with `is_pending = TRUE`; `users.mfa_enabled` remains `FALSE` until explicit TOTP confirmation.
3. The `otpauth://` URI and `shared_secret` are returned **once** during enrollment setup and are never exposed in subsequent API responses or logs.
4. `POST /api/v1/auth/mfa/enroll/confirm` verifies a live 6-digit TOTP code, sets `is_pending = FALSE`, activates `users.mfa_enabled = TRUE`, and generates **10 single-use recovery codes** (`XXXX-XXXX-XXXX`), returning plaintext codes once and persisting only their SHA-256 hashes in `user_mfa_recovery_codes`.

### Login Challenge, Replay Protection & Rate Limiting
- When `users.mfa_enabled = TRUE`, `POST /api/v1/auth/login` creates a restricted session (`mfa_pending = TRUE`, `mfa_verified = FALSE`, 5-minute challenge TTL). Protected endpoints reject `mfa_pending` sessions with `401`.
- `POST /api/v1/auth/mfa/verify` validates the 6-digit code (`±1` time-step drift window) while rejecting any step `<= last_verified_step` to prevent same-window TOTP replay. On success, the session token and CSRF token are rotated and `mfa_verified` becomes `TRUE`.
- `POST /api/v1/auth/mfa/recover` atomically consumes one unused recovery code (`WHERE used_at IS NULL AND revoked_at IS NULL`) and rotates the session.
- `POST /api/v1/auth/mfa/disable` requires both `current_password` and a valid `totp_code`, revokes all remaining recovery codes, and disables MFA.
- All MFA confirmation, challenge, recovery, and disablement attempts are rate-limited (`CLIENTVAULT_MFA_MAX_ATTEMPTS_PER_WINDOW`, bucketed separately for `enroll` vs `verify`) and recorded in `security_events` and firm `audit_events`.

## 2. Deferred MFA Extensions

- **WebAuthn / Passkeys**: Not implemented in Phase 3. `GET /api/v1/auth/security-status` explicitly reports `"webauthn_supported": false`. WebAuthn credential registration and assertion remain deferred to a future phase.
- **Enterprise SSO / SAML / OIDC**: Explicitly out of scope for Phase 3.
