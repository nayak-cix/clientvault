# ClientVault Phase 5 — Human-in-the-Loop Review Workflow

Implemented in [ai_document_service.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/services/ai_document_service.py) and `/api/v1/ai/extractions/*`.

## Lifecycle States

- Pipeline execution creates `ExtractionRun` in `'needs_review'` (when deterministic checks pass) or `'validation_failed'` (when arithmetic/continuity/required-field checks fail); failures during background job handling transition the `BackgroundJob` (`'queued' -> 'running' -> 'failed' | 'dead_letter'`).
- Human reviewers inspect provenance via `GET /api/v1/ai/extractions/{run_id}/compare`, append corrections via `POST /api/v1/ai/extractions/{run_id}/corrections`, and submit final review decisions (`'approved' | 'rejected'`) via `POST /api/v1/ai/extractions/{run_id}/review`.

## Append-Only Corrections & Separation of Duties

- **Original AI Output Preserved**: Human corrections write immutable rows to `extraction_corrections` recording `(original_value_json, corrected_value_json, correction_reason, corrected_by_membership_id)` and update `effective_payload` only (`extracted_payload` remains frozen by PostgreSQL trigger).
- **Optimistic Concurrency**: Both `/corrections` and `/review` enforce `FOR UPDATE` row locking and exact `version` matching (`409 Conflict` on stale writes or post-approval mutation).
- **Authorization & SoD**: Field corrections permit `exceptions:investigate`, `reconciliation:run`, or `adjustments:approve`. Final `'approved' | 'rejected'` decisions require `close:signoff` or `adjustments:approve`, and `'approved'` raises `403 PolicyViolationError` if the approver is the same membership (`created_by_membership_id`) that initiated extraction.
- **No Implicit Financial Posting**: Approving an extraction run verifies structured evidence only; Phase 4 accounting workflows remain explicitly separate.
