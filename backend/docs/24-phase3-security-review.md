# Phase 3 Security Review

## 1. Security Controls Verified

1. **Vetted Cryptography**:
   - Passwords hashed with `argon2-cffi==23.1.0` (`Type.ID`, unique 16-byte salts, configurable cost parameters).
   - TOTP secrets generated with `pyotp==2.9.0` and encrypted at rest using `cryptography==44.0.0` `AESGCM` (AES-256-GCM) with HKDF-SHA256 derived keys and `key_id:user_id` AAD.
   - Opaque session tokens, CSRF tokens, verification tokens, reset tokens, invitation tokens, and recovery codes generated via `secrets` and stored exclusively as SHA-256 hashes.
   - **Key Rotation & Secret Management**: `UserMfaConfig.encryption_key_id` tracks the active key identifier; `AppSettings` rejects placeholder `CLIENTVAULT_MFA_ENCRYPTION_KEY` values in `staging`/`production`.
   - **Quantum-Resistance Claim**: Standard classical cryptography (Argon2id, SHA-256, HMAC-SHA256, AES-256-GCM) is used; no post-quantum claim is made.
2. **Database & RLS Integrity**:
   - `FORCE ROW LEVEL SECURITY` preserved across all Phase 1 tables and extended to `firm_invitations` and `role_permissions`.
   - Pre-firm membership discovery uses transaction-local `app.current_user_id` (`user_scoped_session`) and invitation acceptance uses transaction-local `app.current_invitation_token_hash` (`invitation_token_session`); both GUCs are reset on pool `checkin`.
   - `security_events` protected by `trg_security_events_immutable` (`BEFORE UPDATE OR DELETE`) and `SELECT`/`INSERT`-only grants for `clientvault_app`.
3. **Abuse, Proxy Trust & Rate-Limit Posture (Phase 3.1 Hardened)**:
   - `HybridRateLimiter` uses an atomic Redis Lua `EVAL` script (`INCR` + `EXPIRE` + self-healing `TTL` check) so rate-limit keys cannot remain persistent without expiry and concurrent requests cannot race past limits.
   - `AppSettings` requires `CLIENTVAULT_REDIS_URL` in `staging`/`production` when `rate_limit_require_redis_in_prod=True`, and `HybridRateLimiter` fails closed (`503 ServiceUnavailableError`) whenever `redis_required=True` or in `staging`/`production` if Redis errors occur.
   - MFA endpoints enforce user-scoped `mfa:enroll_init`, `mfa:enroll`, shared `mfa:verify` (`/verify`, `/recover`, `/disable`), and cross-endpoint `mfa:aggregate` quotas.
   - Client IP extraction (`backend/app/security/network.py`) ignores `X-Forwarded-For` unless `request.client.host` is inside `CLIENTVAULT_TRUSTED_PROXY_CIDRS` (default `[]`), validates every hop, walks right-to-left, and rejects malformed forwarded headers. Operators deploying behind nginx/ALB must configure only exact proxy CIDRs (never `0.0.0.0/0`).
   - Session expiration (`idle_expires_at`, `absolute_expires_at`, `remember_me` TTLs) persists `revoked_at` + `revocation_reason='expired'` atomically before rejecting requests.
4. **Git & Secret Hygiene**:
   - Repository initialized with `.gitignore` excluding `.env`, `.env.*`, `backend/.venv/`, `*.dump`, `*.key`, `*.pem`, `storage/`, and build artifacts.

## 2. Explicit Phase 3 Scope Boundaries & Future Items

- **WebAuthn / Passkeys**: Documented extension; `webauthn_supported = false`.
- **Enterprise SSO (SAML / OIDC)**: Deferred; not implemented.
- **Email Delivery Transport**: Abstracted behind `EmailNotificationProvider`; production SMTP/SES adapter belongs to deployment/Phase 4+ integration.
- **Business Domain APIs (Clients, Transactions, Reconciliation, Close, AI/RAG)**: Strictly excluded from Phase 3 and deferred to Phases 4+.
- **Environment Limitations**: Live Docker Compose runtime and live `redis-server` daemon execution remain unverified on this host (Redis rate limiter & cache fallback verified via protocol doubles and failure injection).
