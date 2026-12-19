"""Secure document storage adapter, binary signature verification, and antivirus gate."""

from __future__ import annotations

import hashlib
import io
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

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.exceptions import ConfigurationError, PolicyViolationError, ValidationError

_MAX_ZIP_EXPANSION_RATIO = 50
_MAX_ZIP_ENTRIES = 250
_DOC_ENVELOPE_MAGIC = b"CVDOC1\x00\x01"
_STAGING_ENVELOPE_MAGIC = b"CVSTG1\x00\x01"
_DEV_DOC_FALLBACK_KEY = b"clientvault-local-dev-only-document-key-do-not-use-in-prod"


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

        return self._interpret_reply(raw_reply)

    def scan_bytes(self, data: bytes, *, timeout_seconds: float = 60.0) -> AntivirusScanResult:
        """Scan in-memory bytes directly via clamd zINSTREAM without disk plaintext."""
        if not self._socket_path and not self._host:
            return AntivirusScanResult(
                status="scan_unavailable",
                detail="ClamAV daemon endpoint is not configured",
                engine_name="clamd",
            )
        if len(data) > self._max_scan_bytes:
            return AntivirusScanResult(
                status="failed",
                detail=f"File size ({len(data)} bytes) exceeds bounded ClamAV scan limit ({self._max_scan_bytes} bytes)",
                engine_name="clamd",
            )
        try:
            with self._connect(timeout_seconds=timeout_seconds) as sock:
                sock.sendall(b"zINSTREAM\x00")
                view = memoryview(data)
                for off in range(0, len(data), 65536):
                    chunk = view[off : off + 65536]
                    sock.sendall(struct.pack("!I", len(chunk)) + chunk.tobytes())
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
        return self._interpret_reply(raw_reply)

    @staticmethod
    def _interpret_reply(raw_reply: str) -> AntivirusScanResult:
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

    def scan_bytes(self, data: bytes, *, timeout_seconds: float = 60.0) -> AntivirusScanResult:
        if self._daemon.ping(timeout_seconds=min(self._connect_timeout_seconds, timeout_seconds)):
            return self._daemon.scan_bytes(data, timeout_seconds=timeout_seconds)
        if self._require_daemon:
            return AntivirusScanResult(
                status="scan_unavailable",
                detail="Required ClamAV daemon (clamd) is unavailable; unscanned files cannot enter processing",
                engine_name="clamd",
            )
        # CLI clamscan requires a filesystem path; isolate in a 0o700 dir and zero-wipe immediately.
        with tempfile.TemporaryDirectory(prefix="cv_av_") as tmp_dir:
            os.chmod(tmp_dir, 0o700)
            tmp_file = Path(tmp_dir) / "payload"
            tmp_file.write_bytes(data)
            os.chmod(tmp_file, 0o600)
            try:
                return self._cli.scan_file(tmp_file, timeout_seconds=timeout_seconds)
            finally:
                _scrub_and_unlink(tmp_file)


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


def validate_zip_container_safety(
    source: Path | bytes,
    *,
    max_uncompressed_bytes: int,
) -> None:
    """Guard XLSX ZIP containers against archive bombs and nested path traversal."""
    zip_target: Path | io.BytesIO = (
        io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
    )
    if not zipfile.is_zipfile(zip_target):
        raise ValidationError("Invalid OOXML XLSX archive container")
    if isinstance(zip_target, io.BytesIO):
        zip_target.seek(0)
    total_uncompressed = 0
    with zipfile.ZipFile(zip_target, "r") as zf:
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


def _scrub_and_unlink(path: Path) -> None:
    """Overwrite temporary file bytes with zeros before unlinking."""
    try:
        if path.exists() and path.is_file():
            size = path.stat().st_size
            if size > 0:
                with path.open("r+b") as handle:
                    remaining = size
                    zero_chunk = b"\x00" * min(65536, remaining)
                    while remaining > 0:
                        step = min(len(zero_chunk), remaining)
                        handle.write(zero_chunk[:step])
                        remaining -= step
                    handle.flush()
            path.unlink(missing_ok=True)
    except OSError:
        path.unlink(missing_ok=True)


class DocumentEnvelopeCipher:
    """Envelope AES-256-GCM encryption for stored documents with key-ring rotation and AAD."""

    def __init__(
        self,
        *,
        active_key_material: str | None,
        active_key_id: str = "local-dev-kms-key-v1",
        keyring: dict[str, str] | None = None,
        env: str = "development",
    ) -> None:
        if env in ("staging", "production"):
            if not active_key_material or active_key_id == "local-dev-kms-key-v1":
                raise ConfigurationError(
                    "Document encryption key material and non-default encryption_key_id are required in staging/production"
                )
        self._active_key_id = active_key_id
        self._keks: dict[str, bytes] = {}
        materials: dict[str, str] = dict(keyring or {})
        if active_key_material:
            materials[active_key_id] = active_key_material
        elif active_key_id not in materials:
            self._keks[active_key_id] = self._derive_kek(_DEV_DOC_FALLBACK_KEY, active_key_id)

        for kid, mat in materials.items():
            self._keks[kid] = self._derive_kek(mat.encode("utf-8"), kid)

    @property
    def active_key_id(self) -> str:
        return self._active_key_id

    @staticmethod
    def _derive_kek(raw_ikm: bytes, key_id: str) -> bytes:
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=b"clientvault-doc-envelope-v1",
            info=f"documents:{key_id}".encode("utf-8"),
        )
        return hkdf.derive(raw_ikm)

    def encrypt(self, plaintext: bytes, *, associated_data: str = "") -> bytes:
        kek = self._keks[self._active_key_id]
        key_id_bytes = self._active_key_id.encode("utf-8")
        aad = f"doc-v1:{self._active_key_id}:{associated_data}".encode("utf-8")
        dek = os.urandom(32)
        kek_nonce = os.urandom(12)
        wrapped_dek = AESGCM(kek).encrypt(kek_nonce, dek, aad)
        data_nonce = os.urandom(12)
        ciphertext = AESGCM(dek).encrypt(data_nonce, plaintext, aad)
        return (
            _DOC_ENVELOPE_MAGIC
            + struct.pack("!H", len(key_id_bytes))
            + key_id_bytes
            + kek_nonce
            + struct.pack("!H", len(wrapped_dek))
            + wrapped_dek
            + data_nonce
            + ciphertext
        )

    @staticmethod
    def inspect_key_id(blob: bytes) -> str:
        if not blob.startswith(_DOC_ENVELOPE_MAGIC):
            raise PolicyViolationError("Stored document is missing required AES-256-GCM envelope")
        pos = len(_DOC_ENVELOPE_MAGIC)
        if len(blob) < pos + 2:
            raise PolicyViolationError("Malformed document encryption header")
        (kid_len,) = struct.unpack("!H", blob[pos : pos + 2])
        pos += 2
        if len(blob) < pos + kid_len:
            raise PolicyViolationError("Malformed document key identifier")
        return blob[pos : pos + kid_len].decode("utf-8")

    def decrypt(self, blob: bytes, *, associated_data: str = "") -> bytes:
        if not blob.startswith(_DOC_ENVELOPE_MAGIC):
            raise PolicyViolationError("Stored document is missing required AES-256-GCM envelope")
        pos = len(_DOC_ENVELOPE_MAGIC)
        try:
            (kid_len,) = struct.unpack("!H", blob[pos : pos + 2])
            pos += 2
            key_id = blob[pos : pos + kid_len].decode("utf-8")
            pos += kid_len
            kek_nonce = blob[pos : pos + 12]
            pos += 12
            (wdek_len,) = struct.unpack("!H", blob[pos : pos + 2])
            pos += 2
            wrapped_dek = blob[pos : pos + wdek_len]
            pos += wdek_len
            data_nonce = blob[pos : pos + 12]
            pos += 12
            ciphertext = blob[pos:]
            if len(kek_nonce) != 12 or len(data_nonce) != 12 or not wrapped_dek or not ciphertext:
                raise ValueError("Truncated envelope")
        except (struct.error, UnicodeDecodeError, ValueError) as exc:
            raise PolicyViolationError("Malformed encrypted document envelope") from exc

        kek = self._keks.get(key_id)
        if kek is None:
            raise PolicyViolationError(f"Unknown document encryption key_id '{key_id}'")
        aad = f"doc-v1:{key_id}:{associated_data}".encode("utf-8")
        try:
            dek = AESGCM(kek).decrypt(kek_nonce, wrapped_dek, aad)
            return AESGCM(dek).decrypt(data_nonce, ciphertext, aad)
        except InvalidTag as exc:
            raise PolicyViolationError("Failed to authenticate/decrypt stored document") from exc


class StorageAdapter(Protocol):
    """Tenant-scoped opaque binary storage adapter."""

    @property
    def active_key_id(self) -> str: ...

    def allocate_key(self, *, firm_id: uuid.UUID, client_id: uuid.UUID) -> str: ...

    def resolve_path(self, storage_key: str) -> Path: ...

    def read_bytes(
        self, storage_key: str, *, max_bytes: int, associated_data: str = ""
    ) -> bytes: ...

    def delete_object(self, storage_key: str) -> None: ...


class LocalFilesystemStorageAdapter:
    """Encrypted local filesystem storage enforcing containment and AES-256-GCM at rest."""

    def __init__(
        self,
        base_path: str | Path,
        *,
        cipher: DocumentEnvelopeCipher | None = None,
        key_material: str | None = None,
        key_id: str = "local-dev-kms-key-v1",
        keyring: dict[str, str] | None = None,
        env: str = "development",
    ) -> None:
        self._root = Path(base_path).resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._cipher = cipher or DocumentEnvelopeCipher(
            active_key_material=key_material,
            active_key_id=key_id,
            keyring=keyring,
            env=env,
        )
        self._staging_keys: dict[Path, bytes] = {}

    @property
    def root(self) -> Path:
        return self._root

    @property
    def active_key_id(self) -> str:
        return self._cipher.active_key_id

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
        os.chmod(staging_dir, 0o700)
        fd, tmp_name = tempfile.mkstemp(prefix="upload_", dir=str(staging_dir))
        os.close(fd)
        path = Path(tmp_name)
        os.chmod(path, 0o600)
        self._staging_keys[path] = os.urandom(32)
        return path

    def write_encrypted_staging(self, staging_path: Path, plaintext: bytes) -> None:
        key = self._staging_keys.get(staging_path)
        if key is None:
            key = os.urandom(32)
            self._staging_keys[staging_path] = key
        nonce = os.urandom(12)
        ct = AESGCM(key).encrypt(nonce, plaintext, staging_path.name.encode("utf-8"))
        staging_path.write_bytes(_STAGING_ENVELOPE_MAGIC + nonce + ct)
        os.chmod(staging_path, 0o600)

    def read_encrypted_staging(self, staging_path: Path) -> bytes:
        raw = staging_path.read_bytes()
        if raw.startswith(_STAGING_ENVELOPE_MAGIC):
            key = self._staging_keys.get(staging_path)
            if key is None:
                raise PolicyViolationError("Missing ephemeral staging decryption key")
            pos = len(_STAGING_ENVELOPE_MAGIC)
            nonce = raw[pos : pos + 12]
            ct = raw[pos + 12 :]
            try:
                return AESGCM(key).decrypt(nonce, ct, staging_path.name.encode("utf-8"))
            except InvalidTag as exc:
                raise PolicyViolationError("Failed to authenticate encrypted staging file") from exc
        return raw

    def discard_staging_file(self, staging_path: Path) -> None:
        self._staging_keys.pop(staging_path, None)
        _scrub_and_unlink(staging_path)

    def commit_staging_file(
        self,
        staging_path: Path,
        storage_key: str,
        *,
        associated_data: str = "",
    ) -> Path:
        dest = self.resolve_path(storage_key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        plaintext = self.read_encrypted_staging(staging_path)
        encrypted_blob = self._cipher.encrypt(plaintext, associated_data=associated_data)
        fd, tmp_dest_name = tempfile.mkstemp(prefix=".commit_", dir=str(dest.parent))
        tmp_dest = Path(tmp_dest_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(encrypted_blob)
                handle.flush()
            os.chmod(tmp_dest, 0o600)
            os.replace(tmp_dest, dest)
            os.chmod(dest, 0o600)
        except Exception:
            tmp_dest.unlink(missing_ok=True)
            raise
        finally:
            self.discard_staging_file(staging_path)
        return dest

    def read_bytes(
        self,
        storage_key: str,
        *,
        max_bytes: int,
        associated_data: str = "",
    ) -> bytes:
        path = self.resolve_path(storage_key)
        if not path.exists():
            raise FileNotFoundError("Stored document missing for key")
        size = path.stat().st_size
        # Envelope overhead is ~128 bytes; bound disk read strictly.
        if size > max_bytes + 4096:
            raise ValidationError("Stored file exceeds bounded read size")
        blob = path.read_bytes()
        plaintext = self._cipher.decrypt(blob, associated_data=associated_data)
        if len(plaintext) > max_bytes:
            raise ValidationError("Stored file exceeds bounded read size")
        return plaintext

    def rotate_object_key(self, storage_key: str, *, associated_data: str = "") -> str:
        """Re-encrypt an existing stored document under the active key_id."""
        path = self.resolve_path(storage_key)
        if not path.exists():
            raise FileNotFoundError("Stored document missing for key")
        plaintext = self._cipher.decrypt(path.read_bytes(), associated_data=associated_data)
        reencrypted = self._cipher.encrypt(plaintext, associated_data=associated_data)
        fd, tmp_name = tempfile.mkstemp(prefix=".rotate_", dir=str(path.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(reencrypted)
                handle.flush()
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, path)
            os.chmod(path, 0o600)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        return self._cipher.active_key_id

    def delete_object(self, storage_key: str) -> None:
        path = self.resolve_path(storage_key)
        _scrub_and_unlink(path)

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
