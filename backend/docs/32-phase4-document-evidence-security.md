# ClientVault Phase 4 — Document & Evidence Security

## Metadata Validation & Abuse Prevention

`DocumentRegisterRequest` enforces strict validation prior to persistence:

- **Filename Sanitization**: Rejects empty filenames, null bytes (`\x00`), forward/back slashes (`/`, `\`), and parent directory traversal sequences (`..`).
- **MIME Allowlist**: Permits only `application/pdf`, `text/csv`, `text/plain`, `application/json`, `image/png`, `image/jpeg`, and `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`.
- **Size & Integrity Bounds**: Requires `0 < byte_size <= 52,428,800` (50 MiB) and lowercase 64-character hex `sha256_digest` (`^[0-9a-f]{64}$`).

## Server-Controlled Storage References & Response Sanitization

- `DocumentService.register_document()` always generates an opaque, non-guessable storage path server-side (`firms/{firm_id}/clients/{client_id}/{uuid4()}`) paired with `settings.encryption_key_id` and `encryption_algo='AES-256-GCM'`. Clients cannot specify `storage_key`.
- `DocumentResponse` omits `storage_key`, `storage_backend`, `encryption_key_id`, `encryption_algo`, and `deleted_at`, preventing disclosure of internal filesystem/object-store layouts or KMS key identifiers.

## Ownership & Cross-Tenant Evidence Linking

- Every document retrieval and `POST /api/v1/documents/evidence-links` executes inside `tenant_session(session_factory, active_firm_id)` with `FORCE ROW LEVEL SECURITY`.
- Linking verifies active non-deleted `Document` ownership plus exact `client_id` / `firm_id` ownership for `transaction_id`, `exception_id`, and `reconciliation_match_id` (`ValidationError` on client mismatch; `NotFoundError` when hidden across firms by RLS).

## Scope Boundary

Binary file multipart streaming, antivirus scanning hooks, and OCR/AI extraction pipelines are deferred beyond Phase 4; Phase 4 registers validated document metadata and cryptographic provenance only.
