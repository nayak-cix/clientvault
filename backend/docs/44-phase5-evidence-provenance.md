# ClientVault Phase 5 — Evidence Provenance Architecture

Implemented via PostgreSQL tables `document_ocr_results`, `extraction_runs`, `extracted_fields`, and `extraction_corrections` in migration [20261212_0005_phase5_ai_document_intelligence.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/alembic/versions/20261212_0005_phase5_ai_document_intelligence.py).

## Traceability Chain

Every extracted field value is traceable end-to-end:

`Document` (`firm_id`, `sha256_digest`, `scan_status`) -> `DocumentOcrResult` (`raw_text_hash`, `normalized_pages` with page numbers, bounding boxes, and table rows) -> `ExtractionRun` (`provider_name`, `model_name`, `model_version`, `prompt_version`, `schema_version`, frozen `extracted_payload`, `created_at`) -> `ExtractedField` (`field_path`, `raw_value_text`, `normalized_value_json`, `page_number`, `source_snippet`, `bounding_box`, `extraction_method`, `ocr_confidence`, `extraction_confidence`, `validation_status`).

## Database Immutability & Tamper Protection

- `cv_p5_immutable_provenance()` triggers (`BEFORE UPDATE OR DELETE`) protect `document_ocr_results`, `extracted_fields`, and `extraction_corrections` as strictly append-only provenance logs — enforced even against privileged roles, while `clientvault_app` holds `SELECT, INSERT` grants only.
- `cv_p5_protect_extraction_snapshot()` prevents modifying `extraction_runs.extracted_payload` after insertion, locks `'approved'` runs from reverting, and auto-increments `version` on permitted updates.
