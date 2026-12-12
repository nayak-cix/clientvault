# ClientVault Phase 5 — Model Orchestration & Provider Abstraction

Implemented in [models_adapter.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/ai/models_adapter.py) and configured via `AppSettings` ([config.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/core/config.py)).

## Supported Adapters (`ModelProvider` Protocol)

| Provider | Configuration Setting | Behavior & Privacy Controls |
| :--- | :--- | :--- |
| **`DisabledModelProvider`** *(default)* | `ai_provider="disabled"` | Zero outbound network calls; deterministic OCR/extraction/validation and rule engines run autonomously |
| **`OllamaModelProvider`** | `ai_provider="ollama"`, `ollama_base_url` | Local inference over HTTP `/api/tags` and `/api/chat` (`format="json"`, `temperature=0`), bounded retries (`ai_max_retries`), timeout (`ai_request_timeout_seconds`), loopback permitted by default |
| **`OpenAICompatibleModelProvider`** | `ai_provider="openai_compatible"`, `ai_allow_external_provider=true` | HTTPS external inference adapter enforcing explicit `CLIENTVAULT_AI_ALLOW_EXTERNAL_PROVIDER=true` opt-in at both Pydantic settings startup and runtime URL validation; Bearer secret held in `SecretStr` and never logged |

## Sanitized Health Diagnostics

`GET /api/v1/ai/providers/status` surfaces configured OCR, antivirus toggle, model provider name/mode, availability boolean, discovered local models (when Ollama is running), and external opt-in flag without leaking API keys, raw endpoint secrets, or credentials.

## Environment Limitation Notice

Although `/usr/local/bin/ollama` is installed on the host, the Ollama HTTP daemon (`127.0.0.1:11434`) was not running during Phase 5 verification (`OLLAMA_DAEMON:UNAVAILABLE`). Ollama reachability failure handling was verified live (`available=False`), while structured LLM inference responses and injection resistance were exercised via stubbed `ModelProvider` adapters.
