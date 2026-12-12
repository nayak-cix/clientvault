# ClientVault Phase 5 — AI Processing & Document Intelligence Architecture

Phase 5 introduces a modular AI document intelligence and advisory financial analysis subsystem layered cleanly atop Phases 1–4 without modifying Phase 1–4 API contracts or introducing autonomous accounting mutations.

## Core Design Principles

1. **Untrusted AI Output Boundary**: Every document and LLM response is treated as untrusted data. No AI component can post transactions, close periods, approve adjustments, resolve exceptions, or mark transactions reconciled.
2. **Local-First & Provider-Independent**: OCR extraction (`OcrProvider`), virus scanning (`AntivirusScanner`), storage (`StorageAdapter`), and model inference (`ModelProvider`) communicate through explicit Python protocols so local deployments function deterministically without cloud dependencies.
3. **Separation of Concerns**:
   - `backend/app/ai/storage.py`: Bounded binary streaming staging, magic-byte validation, archive-bomb protection, opaque filesystem containment, and `ClamAVScanner`.
   - `backend/app/ai/ocr.py`: Normalized multi-page `OcrNormalizedDocument`, `OcrPage`, `OcrTextBlock`, and `OcrTable` generation.
   - `backend/app/ai/extraction.py`: Typed Pydantic v2 `Decimal` extraction with field-level page/snippet provenance.
   - `backend/app/ai/validation.py`: Independent deterministic arithmetic, continuity, currency, date, and duplicate-reference verification.
   - `backend/app/ai/reconciliation_assistant.py`: Deterministic-first and configurable fuzzy reconciliation candidate generator.
   - `backend/app/ai/models_adapter.py`: Ollama and opt-in OpenAI-compatible structured JSON adapters with retries, timeouts, and health checks.
   - `backend/app/ai/security.py`: Prompt-injection fencing, forbidden-key filtering, and SSRF/egress guardrails.
   - Services (`document_ingestion_service.py`, `ai_document_service.py`, `ai_intelligence_service.py`) coordinate `tenant_session()` transactions, RBAC (`AuthorizationService`), and hash-chained `AuditService` records.
