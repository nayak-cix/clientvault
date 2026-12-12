# ClientVault Phase 5 — Test Inventory & Acceptance Results

## Acceptance Gate Counts (`2026-12-12`)

- **Command**: `backend/.venv/bin/python -m pytest -v -ra --tb=short backend/tests`
- **Database Runtime**: Native PostgreSQL 15.18 cluster (`pg_cluster` fixture, non-superuser `clientvault_app` + `clientvault_migrator`)
- **Exact Counts**:
  - **Collected**: `57`
  - **Passed**: `57` (`50` Phase 1–4 regression + `7` Phase 5)
  - **Failed**: `0`
  - **Skipped**: `0`
  - **Errored**: `0`
  - **Warnings**: `1` (Starlette/AnyIO `BlockingPortal` deprecation warning)
  - **Duration**: `118.77s`

## Phase 5 Test Inventory (`7` Tests)

| Test Module | Test Name | Coverage |
| :--- | :--- | :--- |
| `test_phase5_ingestion_and_security.py` | `test_binary_upload_security_signatures_duplicates_and_rls` | Auditor upload denial (`403`), filename `..` traversal (`422`), `MZ` spoofed PDF (`403`), plain-text spoofed PDF (`422`), bad MIME (`422`), oversized stream (`413`), XLSX zip-traversal bomb (`403`), secret/path stripping, duplicate SHA-256 (`409`), cross-firm RLS denial (`404`) |
| `test_phase5_ingestion_and_security.py` | `test_malware_and_unscanned_documents_fail_closed_with_real_clamav_integration` | Malware rejection (`document.malware_blocked` audit event + `403`), fail-closed `ClamAVScanner` (`scan_unavailable`), blocking unscanned docs from AI processing (`403`) |
| `test_phase5_ingestion_and_security.py` | `test_prompt_injection_isolation_tool_blocking_and_external_consent_controls` | Delimiter escape neutralization & injection signals, rejection of AI `tool_call`/`sql` directives, SSRF & external consent enforcement, job failure & savepoint rollback on compromised mock LLM output |
| `test_phase5_ocr_extraction_validation_and_review.py` | `test_pdf_invoice_extraction_provenance_immutability_and_human_review_sod` | Real Flate-compressed PDF extraction, `Decimal` & missing-vs-zero semantics, page/snippet provenance, append-only corrections preserving frozen `extracted_payload`, SoD self-approval denial (`403`), `FORCE RLS` & trigger immutability verification on all 5 Phase 5 tables |
| `test_phase5_ocr_extraction_validation_and_review.py` | `test_multipage_bank_continuity_validation_failures_and_evaluation_metrics` | Multi-page statement continuity validation failure, image OCR missing-engine warning (`0.0000` confidence without fabrication), synthetic benchmark `Precision=1.0`, `Recall=1.0`, `F1=1.0`, `Validation Accuracy=1.0` |
| `test_phase5_jobs_intelligence_and_reconciliation.py` | `test_async_job_idempotency_retry_savepoint_and_failure_recovery` | Asynchronous queueing, duplicate job idempotency, transient failure savepoint rollback, retry execution recovery |
| `test_phase5_jobs_intelligence_and_reconciliation.py` | `test_exception_intelligence_reconciliation_assist_and_provider_status` | Advisory exception intelligence + `InvestigationRecord` sync without mutating exception status, deterministic-first reconciliation match candidates without mutating `posted` transactions, provider health check including unreachable local Ollama probe (`available=False`) |

## Live vs. Mocked / Unavailable Runtimes

- **Live Verified**: Native PostgreSQL 15.18 (`FORCE RLS`, triggers, `20261212_0005` Alembic upgrade/downgrade cycle), pure-Python text/PDF/XLSX parsing, synthetic benchmark runner, `/usr/bin/clamscan` cold invocation (`TimeoutExpired` fail-closed observed at `15s`; `av_timeout_seconds` raised to `30.0s`), live HTTP loopback check confirming Ollama daemon unavailable.
- **Mocked / Absent**: Live `redis-server` (`REDIS:UNAVAILABLE`), live Docker Compose daemon (`DOCKER:UNAVAILABLE`), running Ollama LLM inference runtime (`OLLAMA_DAEMON:UNAVAILABLE`), optical OCR binaries (`tesseract`/`paddleocr` absent). Stub adapters covered malware-infected EICAR handling, LLM structured JSON/tool-injection paths, and flaky OCR retry transitions.

## Preserved Final Pytest Summary

```text
57 passed, 1 warning in 118.77s (0:01:58)
```
