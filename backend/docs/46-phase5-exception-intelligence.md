# ClientVault Phase 5 — AI-Assisted Exception Intelligence

Implemented in `AiIntelligenceService.analyze_exception_intelligence()` ([ai_intelligence_service.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/services/ai_intelligence_service.py)) via `POST /api/v1/ai/exception-intelligence`.

## Deterministic Findings vs. Probabilistic Hypotheses

`ai_analysis_results` separates factual deterministic checks from optional LLM hypotheses:

- **Deterministic Findings (`deterministic_findings`)**:
  - `missing_supporting_document`: Client transactions with zero linked `evidence_links`.
  - `period_date_mismatch`: Transactions dated outside the target `accounting_periods` interval.
  - `unusual_transaction_amount`: Transactions exceeding `mean + 2 * stddev` over client transactions (`>= 3` transactions).
  - `repeated_exception_pattern`: Clients with recurring recorded exceptions (`>= 2`).
  - Failed deterministic extraction validations (arithmetic errors, duplicate invoice numbers) across client documents.
- **AI Hypotheses (`ai_hypotheses`)**: Populated only when a configured `ModelProvider` is healthy; isolated via `sanitize_untrusted_text()`, labeled `advisory_only: true` and `requires_human_review: true`.

## Non-Mutation & Investigation Integration

- Database `CHECK` constraints enforce `advisory_only = TRUE` and `untrusted_input_isolated = TRUE` on `ai_analysis_results`.
- When `exception_id` is supplied, an advisory Phase 1 `InvestigationRecord` summary is also persisted (`is_ai_advisory = TRUE`).
- Exception intelligence never modifies `exceptions.status`, posted `transactions`, or `ledger_entries`.
