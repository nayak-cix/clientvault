# ClientVault Phase 5 — Data Retention, Privacy & Tenant Isolation

## Retention & Provenance Boundaries

- **Immutable Provenance Tables**: `document_ocr_results`, `extracted_fields`, and `extraction_corrections` prohibit `UPDATE` and `DELETE` via `cv_p5_immutable_provenance()` triggers and least-privilege `clientvault_app` grants (`SELECT, INSERT` only), preserving evidence lineage alongside `documents.retention_policy_id` and `documents.legal_hold` controls from Phase 1.
- **Frozen AI Output & Review Integrity**: `extraction_runs.extracted_payload` is immutable under `cv_p5_protect_extraction_snapshot()`, while human corrections append non-destructive `extraction_corrections` records.
- **No Unconsented Egress**: External LLM calls are blocked by default (`ai_allow_external_provider=False`), and `AppSettings` redacts keys (`SecretStr`) so secrets never appear in structured JSON logs or API errors.

## Tenant Isolation (`FORCE ROW LEVEL SECURITY`)

Migration `20261212_0005` enables `ROW LEVEL SECURITY` + `FORCE ROW LEVEL SECURITY` with `firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid` across all five new tables (`document_ocr_results`, `extraction_runs`, `extracted_fields`, `extraction_corrections`, `ai_analysis_results`) paired with tenant-composite `(firm_id, id)` foreign keys. On downgrade to `20261212_0004`, triggers, policies, tables, and the four added `documents` columns are deterministically dropped after reversing constraints.
