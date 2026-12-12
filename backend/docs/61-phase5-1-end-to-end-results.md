# ClientVault Phase 5.1 — End-to-End Document Processing Results

Executed live in `test_full_end_to_end_live_pipeline_with_clamav_ollama_and_benchmarks` ([test_phase5_1_e2e_reliability_benchmarks.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/tests/test_phase5_1_e2e_reliability_benchmarks.py)) using **live PostgreSQL 15.18, live `LocalFilesystemStorageAdapter`, live `/usr/bin/clamscan`, live `CompositeOcrProvider`, and live local Ollama `gemma3:1b`**.

## 20-Step End-to-End Verification Checklist

1. **Authenticate & Select Firm Context**: Logged in `staff_preparer` and `partner_approver` with cookie + `X-CSRF-Token` session rotation.
2. **Streaming Upload & Validation**: Streamed standards-compliant Flate-compressed PDF (`880.00` total invoice) to `POST /api/v1/documents/upload` with `X-Correlation-ID`.
3. **File Signature Check**: Accepted `%PDF-1.4` binary while rejecting corrupted `\x00\xffcorrupt-not-pdf` bytes with `422`.
4. **Live Antivirus Scan**: Real `/usr/bin/clamscan` marked document `scan_status='clean'`.
5. **Opaque Tenant Storage**: Stored bytes safely under temporary workspace root without returning `storage_key` or `encryption_key_id`.
6. **Job Enqueue & Synchronous Dispatch**: Enqueued `document.ai_extract` in `background_jobs`.
7. **OCR**: Extracted embedded PDF text blocks with page number `1` and bounding boxes.
8. **Extraction (`ollama:gemma3:1b`)**: `provider_name='ollama'`, `Decimal` amounts preserved (`total='880.0000'`), arithmetic validation passed (`needs_review`).
9. **Human Correction & Comparison**: Preparer corrected `tax_identifier` to `'US-TIN-44-8812'` via `/corrections`, appending `extraction_corrections` while keeping `extracted_payload` immutable.
10. **RBAC & Separation of Duties**: Preparer `review` approval rejected (`403`); different `partner_approver` membership approved cleanly (`status='approved'`).
11. **Audit & Non-Mutation**: Verified `audit_events` recorded `document.ingested`, `document.extraction_completed`, `extraction.fields_corrected`, `extraction.review.approved`, zero new rows created in `transactions`, and zero passwords/keys logged in `caplog`.

Additional scenarios (scanned PDF/TIFF, multi-page bank continuity error, duplicate SHA-256 `409`, EICAR malware rejection `403`, prompt injection blocking) are verified across `test_phase5_*` and `test_phase5_1_*`.
