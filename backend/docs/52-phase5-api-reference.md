# ClientVault Phase 5 — API Reference

All Phase 5 endpoints require active Phase 3 cookie + `X-CSRF-Token` sessions with verified `active_firm_id` and deny-by-default RBAC permissions.

| Method | Endpoint | Permission(s) | Purpose |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/documents/upload` | `documents:upload` | Stream binary upload (up to 50 MiB), validate filename/MIME/magic bytes/ZIP archive, deduplicate SHA-256, run AV scan (`201 Created`) |
| `GET` | `/api/v1/ai/providers/status` | `reconciliation:read` | Sanitized OCR, AV, and LLM runtime status (`200 OK`) |
| `POST` | `/api/v1/ai/documents/{document_id}/process` | `documents:upload` | Enqueue (and optionally execute) idempotent OCR -> extraction -> validation job for `'clean'` documents (`202 Accepted`) |
| `GET` | `/api/v1/ai/jobs/{job_id}` | `documents:read` | Inspect background extraction job status and retry counts (`200 OK`) |
| `POST` | `/api/v1/ai/jobs/{job_id}/execute` | `documents:upload` | Execute or retry queued/failed background extraction job (`200 OK`) |
| `GET` | `/api/v1/ai/documents/{document_id}/ocr` | `documents:read` | Retrieve latest normalized OCR pages, bounding boxes, and warnings (`200 OK`) |
| `GET` | `/api/v1/ai/extractions/{run_id}` | `documents:read` | Retrieve extraction run status, confidence breakdown, and validation findings (`200 OK`) |
| `GET` | `/api/v1/ai/extractions/{run_id}/compare` | `documents:read` | Compare frozen AI `extracted_payload` vs `effective_payload`, corrections, and field provenance (`200 OK`) |
| `POST` | `/api/v1/ai/extractions/{run_id}/corrections` | `exceptions:investigate` OR `reconciliation:run` OR `adjustments:approve` | Record append-only field corrections (`version` optimistic lock; `200 OK`) |
| `POST` | `/api/v1/ai/extractions/{run_id}/review` | `close:signoff` OR `adjustments:approve` | Approve or reject extraction run enforcing `created_by != reviewed_by` SoD (`200 OK`) |
| `POST` | `/api/v1/ai/exception-intelligence` | `exceptions:investigate` | Run read-only deterministic checks + isolated AI hypotheses & `InvestigationRecord` sync (`201 Created`) |
| `POST` | `/api/v1/ai/reconciliation-suggestions` | `reconciliation:run` | Generate deterministic-first & fuzzy candidate matches without mutating ledger/transactions (`201 Created`) |
| `POST` | `/api/v1/ai/analyses/{analysis_id}/review` | `reconciliation:read` | Acknowledge or dismiss advisory analysis (`200 OK`) |
