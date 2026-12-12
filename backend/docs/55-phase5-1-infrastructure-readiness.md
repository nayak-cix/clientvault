# ClientVault Phase 5.1 — Infrastructure Readiness Report

Audit conducted directly on host runtime on `2026-12-13` (4 CPU cores, 5.7 GiB total RAM / 2.4 GiB available, 975 MiB swap, 435 GiB free disk on `/tmp`, no NVIDIA GPU).

## Host Dependency Matrix

| Component | Detected Binary / Artifact | Classification | Evidence & Operational Notes |
| :--- | :--- | :--- | :--- |
| **Python & Venv** | `Python 3.11.2`, `backend/.venv` | **LIVE AND VERIFIED** | All pinned Phase 1–5 dependencies installed; `pytest 8.3.4`, `SQLAlchemy 2.0.36`, `fastapi 0.115.6` |
| **PostgreSQL 15** | `/usr/lib/postgresql/15/bin/postgres` (`15.18`) | **LIVE AND VERIFIED** | Ephemeral native PostgreSQL 15.18 clusters run all migrations (`0001..0005`), RLS, triggers, and ACID tests |
| **Docker Engine & Compose** | `Docker 29.5.3`, `Compose v5.1.4` | **INSTALLED BUT NOT RUNNING** | `unix:///var/run/docker.sock: no such file or directory`; `backend/docker-compose.yml` only defines `postgres` |
| **Ollama Runtime** | `/usr/local/bin/ollama` (`0.17.7`), `gemma3:1b` (778 MB), `qwen3-vl:2b` (1.8 GB) | **LIVE AND VERIFIED** *(user-space ephemeral)* | Default host daemon was stopped; verified live in user-space loopback daemon with `gemma3:1b` (`qwen3-vl:2b` timed out >120s on CPU) |
| **ClamAV CLI (`clamscan`)** | `/usr/bin/clamscan` (`1.4.6`), `/var/lib/clamav/*.cvd` (108 MB, 3,628,215 sigs) | **LIVE AND VERIFIED** | Clean and EICAR detection verified live (~22s–39s cold signature load per invocation) |
| **ClamAV Daemon (`clamd`)** | None on host; socket scanner added in `storage.py` | **NOT INSTALLED** | `ClamAVDaemonScanner` (`zINSTREAM\0`) verified via local TCP socket simulator; falls back cleanly to `clamscan` |
| **Optical OCR (`tesseract`)** | `/usr/bin/pdftoppm` (`22.12.0`), `/usr/bin/gs`; `tesseract` absent | **NOT INSTALLED** | Poppler `pdftoppm` verified live; `TesseractOcrProvider` implemented & tested via TSV shim; optical OCR missing-binary fail-safe verified |
| **Redis Server** | Absent (`which redis-server` empty) | **NOT REQUIRED BY CURRENT ARCHITECTURE** | Core ingestion/jobs run on PostgreSQL `background_jobs`; Redis outage handling & fail-closed prod rate limiting verified |
