"""Secure binary document ingestion service (streaming, magic-bytes, AV scan, deduplication)."""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import AsyncIterator

from app.ai.storage import (
    AntivirusScanResult,
    AntivirusScanner,
    LocalFilesystemStorageAdapter,
    detect_mime_from_signature,
    validate_zip_container_safety,
)
from app.core.config import AppSettings
from app.core.exceptions import ConflictError, NotFoundError, PolicyViolationError, ValidationError
from app.db.models.operations import Document
from app.db.session import tenant_session
from app.repositories.ai import AiDocumentRepository
from app.repositories.clients import ClientRepository
from app.repositories.periods import PeriodRepository
from app.schemas.ai import DocumentIngestResponse
from app.schemas.documents import ALLOWED_DOCUMENT_MIME_TYPES
from app.security.audit import AuditService
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService
from sqlalchemy.orm import Session, sessionmaker


def sanitize_upload_filename(raw_filename: str) -> str:
    cleaned = raw_filename.strip()
    if (
        not cleaned
        or len(cleaned) > 255
        or ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
    ):
        raise ValidationError(
            "Invalid filename; empty names, path separators, NUL bytes, and '..' traversal are prohibited"
        )
    return cleaned


class DocumentIngestionService:
    """Handles streaming binary uploads, signature verification, AV scanning, and tenant storage."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        settings: AppSettings,
        storage: LocalFilesystemStorageAdapter,
        av_scanner: AntivirusScanner,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._storage = storage
        self._av_scanner = av_scanner

    async def ingest_stream(
        self,
        ctx: AuthContext,
        *,
        client_id: uuid.UUID,
        period_id: uuid.UUID | None,
        document_category: str,
        filename: str,
        declared_mime_type: str,
        chunks: AsyncIterator[bytes],
    ) -> DocumentIngestResponse:
        AuthorizationService.authorize(ctx, required_permission="documents:upload")
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        safe_filename = sanitize_upload_filename(filename)
        norm_mime = declared_mime_type.split(";", 1)[0].strip().lower()
        if norm_mime not in ALLOWED_DOCUMENT_MIME_TYPES:
            raise ValidationError(f"Unsupported document MIME type '{norm_mime}'")

        staging_path: Path = self._storage.create_staging_file()
        committed_key: str | None = None
        try:
            sha256 = hashlib.sha256()
            head = bytearray()
            raw_buffer = bytearray()
            total_bytes = 0
            limit = self._settings.max_document_upload_bytes

            async for chunk in chunks:
                if not chunk:
                    continue
                total_bytes += len(chunk)
                if total_bytes > limit:
                    raise ValidationError(
                        f"Uploaded file exceeds maximum allowed size of {limit} bytes"
                    )
                if len(head) < 1024:
                    head.extend(chunk[: 1024 - len(head)])
                sha256.update(chunk)
                raw_buffer.extend(chunk)

            if total_bytes == 0:
                raise ValidationError("Uploaded document cannot be empty")

            raw_bytes = bytes(raw_buffer)
            verified_mime = detect_mime_from_signature(bytes(head), norm_mime, safe_filename)
            if verified_mime == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":
                validate_zip_container_safety(
                    raw_bytes,
                    max_uncompressed_bytes=limit * 4,
                )

            # Persist staging only in AES-256-GCM encrypted form (never raw plaintext).
            self._storage.write_encrypted_staging(staging_path, raw_bytes)
            digest = sha256.hexdigest()
            doc_aad = f"firm={firm_id}:client={client_id}:sha256={digest}"

            # Check duplicate and tenant ownership before AV scan & storage commit
            with tenant_session(self._session_factory, firm_id) as ts:
                client = ClientRepository(ts, firm_id).get_by_id(client_id)
                if client is None or client.status == "archived":
                    raise ConflictError("Target client is missing or archived")
                if period_id is not None:
                    period = PeriodRepository(ts, firm_id).get_by_id(period_id)
                    if period is None or period.client_id != client_id:
                        raise ValidationError(
                            "period_id must exist and belong to the specified client"
                        )

                doc_repo = AiDocumentRepository(ts, firm_id)
                existing_dup = doc_repo.get_active_by_sha256(
                    client_id=client_id, sha256_digest=digest
                )
                if existing_dup is not None:
                    raise ConflictError(
                        "Duplicate document content (SHA-256 already registered for this client)"
                    )

            # Execute antivirus scan (fail-closed if infected or engine unavailable)
            if not self._settings.av_scan_enabled:
                scan_res = AntivirusScanResult(
                    status="scan_unavailable",
                    detail="Antivirus scanning disabled by configuration; blocked from trusted AI processing",
                    engine_name="disabled",
                )
            elif hasattr(self._av_scanner, "scan_bytes"):
                scan_res = self._av_scanner.scan_bytes(
                    raw_bytes, timeout_seconds=self._settings.av_timeout_seconds
                )
            else:
                scan_res = self._av_scanner.scan_file(
                    staging_path, timeout_seconds=self._settings.av_timeout_seconds
                )

            if scan_res.status == "infected":
                with tenant_session(self._session_factory, firm_id) as ts:
                    AuditService.record_firm_audit_event(
                        ts,
                        firm_id=firm_id,
                        actor_user_id=ctx.user_id,
                        actor_membership_id=ctx.active_membership_id,
                        actor_role=ctx.active_role_code or "member",
                        action="document.malware_blocked",
                        entity_type="client",
                        entity_id=client_id,
                        new_state_ref={
                            "filename": safe_filename,
                            "sha256_digest": digest,
                            "scan_engine": scan_res.engine_name,
                        },
                    )
                raise PolicyViolationError(
                    "Uploaded document rejected by antivirus scan"
                )

            storage_key = self._storage.allocate_key(firm_id=firm_id, client_id=client_id)
            self._storage.commit_staging_file(
                staging_path,
                storage_key,
                associated_data=doc_aad,
            )
            committed_key = storage_key

            proc_status = "validated" if scan_res.status == "clean" else "registered"

            with tenant_session(self._session_factory, firm_id) as ts:
                doc = Document(
                    firm_id=firm_id,
                    client_id=client_id,
                    period_id=period_id,
                    storage_backend="configurable_fs",
                    storage_key=storage_key,
                    original_filename=safe_filename,
                    mime_type=verified_mime,
                    byte_size=total_bytes,
                    sha256_digest=digest,
                    encryption_key_id=self._storage.active_key_id,
                    encryption_algo="AES-256-GCM",
                    uploaded_by_membership_id=ctx.active_membership_id,
                    processing_status=proc_status,
                    document_category=document_category,
                    scan_status=scan_res.status,
                    scan_detail=scan_res.detail[:255],
                    legal_hold=False,
                )
                ts.add(doc)
                ts.flush()

                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="document.ingested",
                    entity_type="document",
                    entity_id=doc.id,
                    new_state_ref={
                        "document_category": doc.document_category,
                        "mime_type": doc.mime_type,
                        "byte_size": doc.byte_size,
                        "sha256_digest": doc.sha256_digest,
                        "scan_status": doc.scan_status,
                        "processing_status": doc.processing_status,
                    },
                )
                return DocumentIngestResponse.model_validate(doc)
        except Exception:
            if committed_key is not None:
                try:
                    self._storage.delete_object(committed_key)
                except OSError:
                    pass
            raise
        finally:
            try:
                self._storage.discard_staging_file(staging_path)
            except OSError:
                pass
