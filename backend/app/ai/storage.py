"""Secure document storage adapter, binary signature verification, and antivirus gate."""

from __future__ import annotations

import hashlib
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.core.exceptions import PolicyViolationError, ValidationError

_MAX_ZIP_EXPANSION_RATIO = 50
_MAX_ZIP_ENTRIES = 250


@dataclass(frozen=True)
class AntivirusScanResult:
    """Outcome of scanning an uploaded file prior to AI processing."""

    status: str  # clean | infected | scan_unavailable | failed
    detail: str
    engine_name: str


class AntivirusScanner(Protocol):
    """Pluggable antivirus scanning boundary."""

    def scan_file(self, path: Path, *, timeout_seconds: float = 15.0) -> AntivirusScanResult: ...


class ClamAVScanner:
    """ClamAV CLI (`clamscan`) adapter enforcing fail-closed behavior when unavailable."""

    def __init__(self, binary_path: str | None = None, db_dir: str = "/var/lib/clamav") -> None:
        self._binary = binary_path or shutil.which("clamscan")
        self._db_dir = Path(db_dir)

    def scan_file(self, path: Path, *, timeout_seconds: float = 15.0) -> AntivirusScanResult:
        if not self._binary or not Path(self._binary).exists():
            return AntivirusScanResult(
                status="scan_unavailable",
                detail="Antivirus binary (clamscan) is not installed; unscanned files cannot enter AI processing",
                engine_name="clamav",
            )
        if not self._db_dir.exists() or not any(self._db_dir.glob("*.c*d")):
            return AntivirusScanResult(
                status="scan_unavailable",
                detail="ClamAV signature database is missing; unscanned files cannot enter AI processing",
                engine_name="clamav",
            )
        try:
            proc = subprocess.run(
                [self._binary, "--no-summary", "--infected", str(path)],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            return AntivirusScanResult(
                status="failed",
                detail=f"Antivirus scan execution failed ({type(exc).__name__})",
                engine_name="clamav",
            )

        if proc.returncode == 0:
            return AntivirusScanResult(
                status="clean",
                detail="ClamAV scan passed with zero threats detected",
                engine_name="clamav",
            )
        if proc.returncode == 1:
            return AntivirusScanResult(
                status="infected",
                detail="Malware signature detected during ClamAV scan",
                engine_name="clamav",
            )
        return AntivirusScanResult(
            status="failed",
            detail=f"ClamAV returned exit code {proc.returncode}",
            engine_name="clamav",
        )


class ClamAVDaemonScanner:
    """Persistent `clamd` socket scanner using ClamAV INSTREAM protocol (`zINSTREAM\\0`).

    Fails closed (`scan_unavailable` / `failed`) on socket disconnect, timeout,
    missing signatures, oversized files, or malformed responses so unscanned files never proceed.
    """

    def __init__(
        self,
        *,
        socket_path: str | None = None,
        host: str | None = None,
        port: int = 3310,
        connect_timeout_seconds: float = 5.0,
        max_scan_bytes: int = 52_428_800,
    ) -> None:
        self._socket_path = socket_path
        self._host = host
        self._port = port
        self._connect_timeout_seconds = connect_timeout_seconds
        self._max_scan_bytes = max_scan_bytes

    def _connect(self, *, timeout_seconds: float) -> socket.socket:
        conn_timeout = min(self._connect_timeout_seconds, timeout_seconds)
        if self._socket_path:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(conn_timeout)
            sock.connect(self._socket_path)
            sock.settimeout(timeout_seconds)
            return sock
        if self._host:
            sock = socket.create_connection((self._host, self._port), timeout=conn_timeout)
            sock.settimeout(timeout_seconds)
            return sock
        raise OSError("No clamd Unix socket or TCP host configured")

    def ping(self, *, timeout_seconds: float = 2.0) -> bool:
        try:
            with self._connect(timeout_seconds=timeout_seconds) as sock:
                sock.sendall(b"zPING\x00")
                reply = sock.recv(64)
                return reply.rstrip(b"\x00\r\n") == b"PONG"
        except OSError:
            return False

    def version(self, *, timeout_seconds: float = 2.0) -> str | None:
        try:
            with self._connect(timeout_seconds=timeout_seconds) as sock:
                sock.sendall(b"zVERSION\x00")
                reply = sock.recv(256).decode("utf-8", errors="replace").strip("\x00\r\n ")
                return reply or None
        except OSError:
            return None

    def scan_file(self, path: Path, *, timeout_seconds: float = 60.0) -> AntivirusScanResult:
        if not self._socket_path and not self._host:
            return AntivirusScanResult(
                status="scan_unavailable",
                detail="ClamAV daemon endpoint is not configured",
                engine_name="clamd",
            )
        try:
            file_size = path.stat().st_size
        except OSError as exc:
            return AntivirusScanResult(
                status="failed",
                detail=f"Cannot inspect file before ClamAV scan ({type(exc).__name__})",
                engine_name="clamd",
            )
        if file_size > self._max_scan_bytes:
            return AntivirusScanResult(
                status="failed",
                detail=f"File size ({file_size} bytes) exceeds bounded ClamAV scan limit ({self._max_scan_bytes} bytes)",
                engine_name="clamd",
            )
        try:
            with self._connect(timeout_seconds=timeout_seconds) as sock:
                sock.sendall(b"zINSTREAM\x00")
                streamed = 0
                with path.open("rb") as handle:
                    while True:
                        chunk = handle.read(65536)
                        if not chunk:
                            break
                        streamed += len(chunk)
                        if streamed > self._max_scan_bytes:
                            return AntivirusScanResult(
                                status="failed",
                                detail="Streamed file exceeded bounded ClamAV scan limit",
                                engine_name="clamd",
                            )
                        sock.sendall(struct.pack("!I", len(chunk)) + chunk)
                sock.sendall(struct.pack("!I", 0))

                chunks: list[bytes] = []
                while True:
                    part = sock.recv(4096)
                    if not part:
                        break
                    chunks.append(part)
                    if b"\x00" in part or b"\n" in part:
                        break
                raw_reply = b"".join(chunks).decode("utf-8", errors="replace").strip("\x00\r\n ")
        except TimeoutError:
            return AntivirusScanResult(
                status="failed",
                detail="ClamAV daemon scan timed out",
                engine_name="clamd",
            )
        except OSError as exc:
            return AntivirusScanResult(
                status="scan_unavailable",
                detail=f"ClamAV daemon unavailable ({type(exc).__name__})",
                engine_name="clamd",
            )

        if raw_reply.endswith("OK") and "stream:" in raw_reply.lower():
            return AntivirusScanResult(
                status="clean",
                detail="ClamAV daemon scan passed cleanly",
                engine_name="clamd",
            )
        if "FOUND" in raw_reply:
            return AntivirusScanResult(
                status="infected",
                detail=f"Malware signature detected by clamd ({raw_reply[:160]})",
                engine_name="clamd",
            )
        if "ERROR" in raw_reply.upper():
            return AntivirusScanResult(
                status="failed",
                detail=f"ClamAV daemon returned error ({raw_reply[:160]})",
                engine_name="clamd",
            )
        return AntivirusScanResult(
            status="failed",
            detail=f"Malformed ClamAV daemon response ({raw_reply[:120]!r})",
            engine_name="clamd",
        )


class HybridClamAVScanner:
    """Prefers persistent `clamd` daemon when configured/running, falling back safely to `clamscan` unless daemon is required."""

    def __init__(
        self,
        *,
        socket_path: str | None = None,
        host: str | None = None,
        port: int = 3310,
        connect_timeout_seconds: float = 5.0,
        max_scan_bytes: int = 52_428_800,
        require_daemon: bool = False,
        cli_binary: str | None = None,
        db_dir: str = "/var/lib/clamav",
    ) -> None:
        self._connect_timeout_seconds = connect_timeout_seconds
        self._require_daemon = require_daemon
        self._daemon = ClamAVDaemonScanner(
            socket_path=socket_path,
            host=host,
            port=port,
            connect_timeout_seconds=connect_timeout_seconds,
            max_scan_bytes=max_scan_bytes,
        )
        self._cli = ClamAVScanner(binary_path=cli_binary, db_dir=db_dir)

    def health_check(self) -> tuple[bool, str, str]:
        """Return sanitized (available, engine, detail) without exposing host paths."""
        if self._daemon.ping(timeout_seconds=min(2.0, self._connect_timeout_seconds)):
            ver = self._daemon.version(timeout_seconds=2.0)
            detail = f"clamd reachable ({ver})" if ver else "clamd zPING/PONG verified"
            return True, "clamd", detail
        if self._require_daemon:
            return False, "clamd", "Required ClamAV daemon (clamd) is unreachable"
        if (
            self._cli._binary
            and Path(self._cli._binary).exists()
            and self._cli._db_dir.exists()
            and any(self._cli._db_dir.glob("*.c*d"))
        ):
            return True, "clamscan", "clamd unreachable; clamscan CLI + CVD database available"
        return False, "clamav", "Neither clamd daemon nor clamscan CVD database is available"

    def scan_file(self, path: Path, *, timeout_seconds: float = 60.0) -> AntivirusScanResult:
        if self._daemon.ping(timeout_seconds=min(self._connect_timeout_seconds, timeout_seconds)):
            return self._daemon.scan_file(path, timeout_seconds=timeout_seconds)
        if self._require_daemon:
            return AntivirusScanResult(
                status="scan_unavailable",
                detail="Required ClamAV daemon (clamd) is unavailable; unscanned files cannot enter processing",
                engine_name="clamd",
            )
        return self._cli.scan_file(path, timeout_seconds=timeout_seconds)


def detect_mime_from_signature(head: bytes, declared_mime: str, filename: str) -> str:
    """Verify file magic-byte signatures against declared MIME type to reject spoofing."""
    ext = Path(filename.lower()).suffix
    if head.startswith(b"%PDF-"):
        detected = "application/pdf"
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        detected = "image/png"
    elif head.startswith(b"\xff\xd8\xff"):
        detected = "image/jpeg"
    elif head.startswith((b"II*\x00", b"MM\x00*")):
        detected = "image/tiff"
    elif head.startswith(b"PK\x03\x04"):
        # ZIP-based OOXML spreadsheets (.xlsx)
        detected = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        # Executable / script / polyglot rejection
        if head.startswith((b"MZ", b"\x7fELF", b"#!")):
            raise PolicyViolationError("Executable or script binaries are prohibited")
        if b"\x00" in head[:512]:
            raise ValidationError("Unrecognized binary file signature for declared text/document type")
        if declared_mime == "application/json" or ext == ".json":
            detected = "application/json"
        elif declared_mime == "text/csv" or ext == ".csv":
            detected = "text/csv"
        else:
            detected = "text/plain"

    # Cross-check declared MIME matches signature class
    if detected != declared_mime:
        text_variants = {"text/plain", "text/csv", "application/json"}
        if not (detected in text_variants and declared_mime in text_variants):
            raise ValidationError(
                f"File binary signature '{detected}' does not match declared Content-Type '{declared_mime}'"
            )
    return detected


def validate_zip_container_safety(path: Path, *, max_uncompressed_bytes: int) -> None:
    """Guard XLSX ZIP containers against archive bombs and nested path traversal."""
    if not zipfile.is_zipfile(path):
        raise ValidationError("Invalid OOXML XLSX archive container")
    total_uncompressed = 0
    with zipfile.ZipFile(path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > _MAX_ZIP_ENTRIES:
            raise ValidationError("XLSX archive exceeds permitted entry count")
        for info in infos:
            if ".." in info.filename or info.filename.startswith(("/", "\\")):
                raise PolicyViolationError("Archive entry contains unsafe path traversal")
            total_uncompressed += info.file_size
            if total_uncompressed > max_uncompressed_bytes:
                raise ValidationError("Archive bomb guard triggered: uncompressed size limit exceeded")
            if info.compress_size > 0 and (info.file_size / info.compress_size) > _MAX_ZIP_EXPANSION_RATIO:
                raise ValidationError("Archive bomb guard triggered: excessive compression ratio")


class StorageAdapter(Protocol):
    """Tenant-scoped opaque binary storage adapter."""

    def allocate_key(self, *, firm_id: uuid.UUID, client_id: uuid.UUID) -> str: ...

    def resolve_path(self, storage_key: str) -> Path: ...

    def read_bytes(self, storage_key: str, *, max_bytes: int) -> bytes: ...

    def delete_object(self, storage_key: str) -> None: ...


class LocalFilesystemStorageAdapter:
    """Local filesystem storage enforcing containment within the configured root directory."""

    def __init__(self, base_path: str | Path) -> None:
        self._root = Path(base_path).resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    @property
    def root(self) -> Path:
        return self._root

    def allocate_key(self, *, firm_id: uuid.UUID, client_id: uuid.UUID) -> str:
        return f"firms/{firm_id}/clients/{client_id}/{uuid.uuid4()}"

    def resolve_path(self, storage_key: str) -> Path:
        if ".." in storage_key or storage_key.startswith(("/", "\\")) or "\x00" in storage_key:
            raise PolicyViolationError("Invalid opaque storage key")
        target = (self._root / storage_key).resolve()
        if not target.is_relative_to(self._root):
            raise PolicyViolationError("Storage key escaped configured root directory")
        return target

    def create_staging_file(self) -> Path:
        staging_dir = self._root / ".staging"
        staging_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix="upload_", dir=str(staging_dir))
        os.close(fd)
        return Path(tmp_name)

    def commit_staging_file(self, staging_path: Path, storage_key: str) -> Path:
        dest = self.resolve_path(storage_key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staging_path, dest)
        os.chmod(dest, 0o600)
        return dest

    def read_bytes(self, storage_key: str, *, max_bytes: int) -> bytes:
        path = self.resolve_path(storage_key)
        if not path.exists():
            raise FileNotFoundError(f"Stored document missing for key")
        size = path.stat().st_size
        if size > max_bytes:
            raise ValidationError("Stored file exceeds bounded read size")
        return path.read_bytes()

    def delete_object(self, storage_key: str) -> None:
        path = self.resolve_path(storage_key)
        if path.exists():
            path.unlink()

    def health_check(self) -> tuple[bool, str]:
        """Verify document storage root is writable and report free capacity without leaking paths."""
        try:
            self._root.mkdir(parents=True, exist_ok=True)
            fd, probe = tempfile.mkstemp(prefix=".health_", dir=str(self._root))
            os.close(fd)
            Path(probe).unlink(missing_ok=True)
            usage = shutil.disk_usage(self._root)
            free_mb = usage.free // (1024 * 1024)
            return True, f"Writable local storage ({free_mb} MiB free)"
        except OSError as exc:
            return False, f"Document storage unavailable ({type(exc).__name__})"


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()
