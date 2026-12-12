# ClientVault Phase 5 — Asynchronous Background Processing

Phase 5 reuses the PostgreSQL-backed Phase 1 `background_jobs` table and Phase 2 [BackgroundJobDispatcher](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/workers/jobs.py) (`RetryPolicy` with bounded exponential backoff), requiring neither Redis nor Celery to guarantee ACID job safety.

## Execution & Recovery Guarantees

1. **Idempotent Enqueue**: `POST /api/v1/ai/documents/{document_id}/process` enqueues `job_type='document.ai_extract'` under `idempotency_key=f"doc-ai-{doc.id}-{doc.sha256_digest[:16]}"`, returning existing jobs with `idempotent_replay=True` instead of creating duplicate runs.
2. **Queue vs. Synchronous Modes**: Supports async queueing (`execute_synchronously=False`) followed by explicit worker/endpoint execution (`POST /api/v1/ai/jobs/{job_id}/execute`) and status polling (`GET /api/v1/ai/jobs/{job_id}`), or immediate dispatch (`execute_synchronously=True`).
3. **Savepoint Isolation**: `_DocumentExtractionJobHandler.handle()` runs inside `with session.begin_nested():` within `tenant_session(session_factory, firm_id)`. Transient `TimeoutError` or `PolicyViolationError` failures roll back partial OCR, `ExtractionRun`, and `ExtractedField` inserts atomically while incrementing `attempt_count` and transitioning `status` to `'failed'` (or `'dead_letter'` when `max_attempts` is exhausted) with redacted `error_summary`.
4. **Row Locking & Replay**: `SELECT ... FOR UPDATE` on `background_jobs` prevents concurrent duplicate execution; completed (`'succeeded'`) jobs return cleanly without reprocessing.
