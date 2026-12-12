# ClientVault Phase 5.1 — Live Ollama Inference Verification

Verified using `/usr/local/bin/ollama` (`0.17.7`) running as an isolated loopback user-space daemon (`HOME=/tmp/...`, `OLLAMA_MODELS=/usr/share/ollama/.ollama/models`) against pre-installed CPU models (`4` vCPUs, `2.5 GiB` available RAM, no GPU).

## Installed Models Audited

1. **`gemma3:1b` (`778 MB`)**: Fits comfortably in available RAM; **verified live** across health discovery (`/api/tags`), structured JSON extraction (`/api/chat`, `format="json"`, `temperature=0`), receipt extraction with missing fields left `null`, and hybrid `AiDocumentService` / `extract_financial_document()` execution.
2. **`qwen3-vl:2b` (`1.8 GB`)**: Vision-language optical probe on a Poppler-rendered 150-DPI receipt PNG (`15,775` bytes) exceeded `120s` on CPU-only compute (`httpx.ReadTimeout`), demonstrating that CPU-only deployment should not rely on VLM inference for synchronous OCR.

## Verified Results (`gemma3:1b`)

- **Invoice JSON Extraction**: Extracted `invoice_number='INV-LIVE-2026-09'`, `currency='USD'`, `total='1320.00'` (cold load + inference `59.19s` wall-clock on first invocation; `12,125 ms` runtime duration reported by Ollama).
- **Receipt Missing-Field Handling**: Extracted `merchant='Metro Rail Express'`, `currency='EUR'`, `total='42.50'` without inventing unpresent fields.
- **Timeout & Error Resilience**: Tiny timeout (`0.001s`) raised `ServiceUnavailableError`; stopped daemon reported `available=False` on `health_check()`; malformed JSON HTTP response retried up to `max_retries` and failed safely with zero prompt leakage.
- **External Consent**: External endpoints remain disabled (`ai_allow_external_provider=False`).
