# ClientVault Phase 5 — Secure Document Ingestion & Storage

Implemented in [storage.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/ai/storage.py) and [document_ingestion_service.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/services/document_ingestion_service.py) via `POST /api/v1/documents/upload`.

## Ingestion Pipeline Controls

1. **Bounded Streaming & Resource Caps**: `RequestContextMiddleware` enforces `max_upload_body_bytes` (default 50 MiB) on `/documents/upload` while keeping standard JSON routes capped at 1 MiB. `ingest_stream()` writes chunks directly to a staging file under `.staging/`, computing incremental SHA-256 without loading entire large files into RAM and cleaning up temporary files in `finally:`.
2. **Filename & Format Hygiene**: Empty filenames, NUL bytes, `/` or `\`, and `..` traversal sequences fail with `422`. Declared `Content-Type` must belong to `ALLOWED_DOCUMENT_MIME_TYPES`.
3. **File-Signature Verification**: `detect_mime_from_signature()` inspects magic bytes (`%PDF-`, PNG, JPEG, `PK\x03\x04` OOXML XLSX, text types), immediately rejecting PE (`MZ`), ELF (`\x7fELF`), `#!` scripts (`403`), or spoofed content mismatches (`422`).
4. **Archive-Bomb Protection**: XLSX ZIP containers run through `validate_zip_container_safety()` checking entry count (`<= 250`), uncompressed expansion ratio (`<= 50x`), total uncompressed size, and member `..`/root paths.
5. **Deduplication & Tenant Ownership**: Prior to storage commit, active `(firm_id, client_id, sha256_digest)` duplicates are rejected with `409 Conflict`, and target `Client` / optional `AccountingPeriod` ownership is verified inside `tenant_session()`.
6. **Antivirus Fail-Closed Gate (`ClamAVScanner`)**:
   - `'infected'` -> staged bytes are discarded, `document.malware_blocked` is recorded in `audit_events`, and the upload returns `403`.
   - `'scan_unavailable'` or `'failed'` -> recorded explicitly on `documents.scan_status` with `processing_status='registered'`; `AiDocumentService` blocks non-`'clean'` documents from entering OCR/extraction (`403`).
   - Operational note: `/usr/bin/clamscan` with `/var/lib/clamav/*.cvd` is present on the host, but cold-loading signature databases in single-shot `clamscan` timed out at `15s` in benchmark checks (`av_timeout_seconds` raised to `30.0s`; persistent `clamd`/`clamdscan` is recommended in production).
7. **Opaque Storage Isolation**: `LocalFilesystemStorageAdapter` allocates non-guessable keys (`firms/{firm_id}/clients/{client_id}/{uuid4()}`) with `0600` permissions and `Path.resolve().is_relative_to(root)` containment. API responses omit `storage_key` and `encryption_key_id`.
