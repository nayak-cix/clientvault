# ClientVault Phase 5 — AI-Assisted Reconciliation Support

Implemented in [reconciliation_assistant.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/ai/reconciliation_assistant.py) and exposed via `POST /api/v1/ai/reconciliation-suggestions`.

## Matching Architecture

Candidate generation operates over un-reconciled `transactions` and posted `ledger_entries` within `(firm_id, client_id, period_id)` in two strictly ordered stages:

1. **Deterministic Exact Matching (`deterministic_exact`, score `1.0000`)**:
   - Exact ISO-4217 currency match, exact `Decimal` directional amount match (`debit_amount` vs `credit_amount`), date delta `<= max_date_lag_days`, and reference/foreign-key match (`external_transaction_ref` contained in `journal_batch_ref` or `ledger_entry.transaction_id == tx.id`).
2. **Configurable Fuzzy Candidate Generation (`fuzzy_candidate`)**:
   - Enabled via `ai_reconciliation_fuzzy_enabled` and thresholded by `ai_reconciliation_fuzzy_threshold` (`0.72` default).
   - Weighted composite score: `0.55 * amount_ratio + 0.25 * date_proximity + 0.20 * description_token_jaccard_and_sequence_similarity`.
   - Each suggestion returns explicit `score_components`, human-readable `rationale`, and `requires_human_approval: true`, alongside `unmatched_transaction_ids`.

## Safety Boundaries

- Candidate generation never creates `reconciliation_matches` rows, never transitions transactions to `'reconciled'`, and never posts GL adjustments. Authorized accountants review candidates and explicitly commit matches through Phase 4 reconciliation APIs.
- No production matching accuracy is claimed beyond synthetic benchmark verification until evaluated on labeled client datasets.
