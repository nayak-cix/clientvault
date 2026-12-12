# ClientVault Phase 5.1 — Security Verification Report

## Verified Security Controls

- **Tenant Isolation (`FORCE ROW LEVEL SECURITY`)**: Verified across all Phase 1–5 tables (`document_ocr_results`, `extraction_runs`, `extracted_fields`, `extraction_corrections`, `ai_analysis_results`) plus cross-firm API denial (`404 Not Found`) on binary uploads, OCR reads, extractions, corrections, and evidence links.
- **Authorization & Separation of Duties**: Read-only auditors denied upload (`403`); preparers denied extraction approval (`403`); self-approval by the initiating membership denied (`403 PolicyViolationError`); approved extraction runs immutable thereafter (`409 Conflict` + PostgreSQL trigger enforcement).
- **Binary Upload Hygiene**: Rejected `..`/NUL filenames (`422`), spoofed `MZ` executables declared as PDF (`403`), corrupt binary payloads (`422`), XLSX ZIP path traversal (`403`), oversized streaming payloads (`413`), and duplicate SHA-256 digests (`409`).
- **Malware & Unscanned Gate**: Live `/usr/bin/clamscan` detected and quarantined the standard 68-byte EICAR signature (`403`, audited as `document.malware_blocked`); unscanned documents (`scan_unavailable`) rejected from AI pipeline (`403`).
- **Prompt Injection & Egress Guardrails**: `sanitize_untrusted_text()` escapes delimiter spoofing inside `<untrusted_document_content>`, `validate_structured_ai_output()` blocks LLM `tool_call`/`sql`/`auto_post` keys cleanly, external AI endpoints stay blocked (`ai_allow_external_provider=False`), and `caplog` confirmed zero password/MFA-key/credential leakage during live E2E execution.
