# ClientVault Phase 5 — Prompt-Injection & AI Security Threat Model

Implemented in [security.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/ai/security.py) and enforced across extraction, validation, and model adapters.

## Threat Controls (Untrusted Document Boundary)

| Threat Vector | Control Implemented | Enforcement Verification |
| :--- | :--- | :--- |
| **Direct Prompt Injection / Delimiter Escape** | `sanitize_untrusted_text()` strips NUL/control bytes, neutralizes `<` / `>` tags to HTML entities, fences content in `<untrusted_document_content isolation="strict">`, and records `injection_signals` (`ignore_instructions`, `system_override`, `tool_execution_attempt`, `delimiter_escape`) | DB constraints require `untrusted_input_isolated = TRUE` on `extraction_runs` & `ai_analysis_results`; test verified escaping & signal detection |
| **Document-Triggered Tool Execution / SQL Tampering** | LLMs hold zero tool bindings, DB handles, shell access, or filesystem references; `validate_structured_ai_output()` recursively rejects control keys (`tool_call`, `tool_calls`, `function_call`, `sql`, `shell`, `command`, `execute`, `auto_post`, `auto_approve`, `close_period`, `resolve_exception`) | Compromised LLM test returned `tool_call`/`sql` -> raised `PolicyViolationError`, rolled back savepoint, marked job failed |
| **Hallucinated / Fabricated Numbers** | Numeric fields are populated exclusively by deterministic parsers (`Decimal`); LLM enrichment only fills missing string identifiers verified verbatim in sanitized source text | Tested on malformed/missing-field docs and synthetic evaluation benchmark |
| **External Document Leakage / SSRF** | `validate_provider_endpoint_url()` blocks non-loopback hosts unless `ai_allow_external_provider=True`, requires HTTPS for external endpoints, and rejects private/link-local/reserved IP literals | Unconsented external config & URL construction rejected cleanly (`ValueError` / `PolicyViolationError`) |
| **Cross-Tenant Context Contamination** | Retrieval executes solely inside `tenant_session(session_factory, ctx.active_firm_id)` protected by PostgreSQL `FORCE ROW LEVEL SECURITY` | Cross-tenant upload/OCR/extraction lookups deterministically return `404` |
