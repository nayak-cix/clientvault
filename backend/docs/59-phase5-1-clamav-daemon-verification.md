# ClientVault Phase 5.1 — ClamAV Daemon & Scanner Verification

Implemented persistent socket support alongside CLI scanning in [storage.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/ai/storage.py) and wired into [main.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/main.py).

## Components & Protocol Support

- **`ClamAVDaemonScanner`**: Implements ClamAV's native `zPING\0` and chunked `zINSTREAM\0` binary streaming protocol over either Unix sockets (`clamd_socket_path`) or TCP (`clamd_host`, `clamd_port=3310`), enforcing scan timeouts and failing closed on timeout (`status='failed'`), malformed daemon replies (`status='failed'`), or disconnected sockets (`status='scan_unavailable'`).
- **`HybridClamAVScanner`**: Probes `ClamAVDaemonScanner.ping()` first and streams via `clamd` when available, otherwise falling back cleanly to CLI `ClamAVScanner` (`clamscan`).
- **`av_timeout_seconds`**: Increased default to `60.0s` in [config.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/app/core/config.py) to prevent false timeouts during cold CLI loading of `3,628,215` signatures.

## Verification Results

- **Live `/usr/bin/clamscan` (`1.4.6`)**: Verified against host `/var/lib/clamav/*.cvd` (`108 MB`, Dec 7 database):
  - Clean harmless document -> `rc=0` (`scan_status='clean'`, cold scan latency `21.98s` standalone / `22.98s` end-to-end).
  - Standard 68-byte EICAR test file -> `rc=1` (`scan_status='infected'`, rejected with `403 PolicyViolationError`).
- **`ClamAVDaemonScanner` (`zINSTREAM\0`)**: `clamd` OS daemon binary is **NOT INSTALLED** on this host; `zPING`/`zINSTREAM`/`OK`/`FOUND`/malformed/timeout/disconnected paths were verified against an in-process TCP socket server (`< 5ms` warm scan path).
