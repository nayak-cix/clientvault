# ClientVault Phase 5.1 — Failure Recovery & Reliability Report

All controlled fault-injection scenarios passed verification:

| Failure Mode Tested | Mechanism & Observed Recovery | Source Test |
| :--- | :--- | :--- |
| **Transient OCR Timeout / Worker Exception** | `BackgroundJobDispatcher` savepoint rolls back partial OCR/extraction writes cleanly (`404` on `/ocr`), increments `attempt_count=1`, marks `'failed'` with exponential retry backoff (`0.1s`), and succeeds on attempt `2` (`attempt_count=2`) | `test_async_job_idempotency_retry_savepoint_and_failure_recovery` |
| **Retry Exhaustion (`max_attempts` reached)** | After `2` consecutive crashes, job transitions cleanly to terminal `'dead_letter'` with redacted error summary; duplicate execution replay returns `'dead_letter'` without re-invoking handler | `test_failure_recovery_redis_outage_dead_letter_and_pool_recovery` |
| **Ollama Daemon Unavailable / Timeout / Malformed JSON** | `health_check()` reports `available=False`; `0.001s` timeout and bad JSON trigger bounded retries and raise `ServiceUnavailableError`; extraction safely stays deterministic when daemon unreachable | `test_live_ollama_gemma3_inference_timeout_and_failure_modes` |
| **ClamAV Daemon Disconnect / Timeout / Malformed Reply** | `ClamAVDaemonScanner` fails closed (`'scan_unavailable'` on disconnect, `'failed'` on timeout or garbage response); unscanned documents blocked (`403`) from entering AI extraction | `test_clamd_socket_protocol_modes_and_live_clamscan_eicar_detection` |
| **Redis Outage** | PostgreSQL `background_jobs` continues operating unaffected; `HybridRateLimiter` fails closed (`503`) in production | `test_failure_recovery_redis_outage_dead_letter_and_pool_recovery` |
| **PostgreSQL Pool Disconnection / Invalidation** | `app_engine.dispose()` cleanly invalidates connections; subsequent `tenant_session()` queries re-establish healthy RLS-bound connections | `test_failure_recovery_redis_outage_dead_letter_and_pool_recovery` |
