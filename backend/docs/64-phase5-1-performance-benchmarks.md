# ClientVault Phase 5.1 — Performance & Resource Benchmark Report

Measured on host runtime (`4` CPU cores, `5.7 GiB` RAM / `2.4 GiB` available, no GPU, native PostgreSQL 15.18, `/tmp` local storage).

## Raw Observed Latencies & Throughput

| Workload / Stage | Measured Result | Conditions & Notes |
| :--- | :--- | :--- |
| **Deterministic Small Receipt (1 page, 90 B)** | `1.20 ms` / doc (`833.1 docs/s`) | Digital text OCR + extraction + validation |
| **Deterministic Medium Invoice (5 pages, 3,032 B)** | `12.45 ms` / doc (`80.3 docs/s`) | Includes 50 line items + tax/subtotal arithmetic validation |
| **Deterministic Large Statement (20 pages, 32,094 B)** | `102.40 ms` / doc (`9.8 docs/s`) | Includes 400 transaction continuity rows |
| **Cold `clamscan` (clean file, standalone)** | `21.98s` | Single-shot CLI cold-loading `3,628,215` virus signatures (108 MB) |
| **Cold `clamscan` (EICAR file, standalone)** | `38.78s` (first cold run) / `< 35s` warm disk cache | Drives recommendation to run persistent `clamd` daemon (`< 5ms` TCP socket check verified on test socket) |
| **E2E Binary Upload + Live Cold `clamscan` + DB Commit** | `22.98s` | Full HTTP upload -> SHA-256 -> `clamscan` -> storage -> audit event |
| **Live Ollama `gemma3:1b` Cold Inference** | `59.19s` wall (`12,125 ms` model eval) | First CPU load of 778 MB GGUF weights + structured JSON response |
| **E2E OCR + Live `gemma3:1b` Hybrid Pipeline** | `90.21s` | End-to-end API `/ai/documents/{id}/process` + Postgres provenance persist |
| **Live Ollama `qwen3-vl:2b` Optical VLM Probe** | Timed out at `120.00s` | 1.8 GB VLM too heavy for CPU-only synchronous OCR in 2.4 GiB free RAM |
| **E2E Python Process Peak Traced Memory (`tracemalloc`)** | `3.90 MiB` (API process delta) | Demonstrates chunked upload streaming avoids large buffer spikes |

## Key Bottlenecks Identified

1. **Cold CLI Antivirus DB Load (`~22–39s`)**: Eliminated cleanly in server deployments by enabling persistent `clamd` (`CLIENTVAULT_CLAMD_SOCKET_PATH` or `CLIENTVAULT_CLAMD_HOST`).
2. **CPU-Only LLM Weight Loading (`~47s` cold) & VLM Latency (`>120s`)**: Keep persistent warm `ollama` server in production and prefer `TesseractOcrProvider` over VLMs on CPU nodes.
