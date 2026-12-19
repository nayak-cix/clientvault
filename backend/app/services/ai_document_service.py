"""Asynchronous AI OCR, extraction, validation, provenance, and human-review service."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.ai.embeddings import EmbeddingProvider
from app.ai.extraction import (
    ExtractionOutput,
    FieldProvenanceRecord,
    _parse_decimal,
    extract_financial_document,
    get_payload_value_by_path,
    normalize_and_apply_correction,
)
from app.ai.models_adapter import ModelProvider
from app.ai.ocr import OcrNormalizedDocument, OcrPage, OcrProvider, OcrTable, OcrTextBlock
from app.ai.security import sanitize_untrusted_text
from app.ai.storage import LocalFilesystemStorageAdapter
from app.ai.validation import validate_extraction
from app.core.config import AppSettings
from app.core.exceptions import ConflictError, NotFoundError, PolicyViolationError, ValidationError
from app.db.models.governance import BackgroundJob
from app.db.session import tenant_session
from app.observability.metrics import ObservabilityRegistry
from app.repositories.ai import AiDocumentRepository, ExtractionRepository, OcrResultRepository
from app.repositories.rag import RagDocumentRepository
from app.schemas.ai import (
    BackgroundJobStatusResponse,
    DocumentProcessTriggerResponse,
    ExtractedFieldResponse,
    ExtractionComparisonResponse,
    ExtractionCorrectionRequest,
    ExtractionCorrectionResponse,
    ExtractionReviewDecisionRequest,
    ExtractionRunResponse,
    OcrResultResponse,
)
from app.security.audit import AuditService
from app.services.ai_policy_service import assert_external_ai_authorized
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService
from app.services.rag_ingestion_service import (
    RagIngestionService,
    _build_source_record_for_document,
    _build_source_record_for_invoice_run,
)
from app.workers.jobs import BackgroundJobDispatcher

logger = logging.getLogger("clientvault.ai.document")


class _DocumentExtractionJobHandler:
    """Tenant-safe background job handler executing OCR -> Extraction -> Validation inside savepoint."""

    job_type = "document.ai_extract"

    def __init__(
        self,
        *,
        settings: AppSettings,
        storage: LocalFilesystemStorageAdapter,
        ocr_provider: OcrProvider,
        model_provider: ModelProvider,
        actor_user_id: uuid.UUID | None,
        actor_membership_id: uuid.UUID | None,
        actor_role: str,
        observability: ObservabilityRegistry | None = None,
        embedding_provider: EmbeddingProvider | None = None,
        session_factory: sessionmaker[Session] | None = None,
    ) -> None:
        self._settings = settings
        self._storage = storage
        self._ocr = ocr_provider
        self._model = model_provider
        self._actor_user_id = actor_user_id
        self._actor_membership_id = actor_membership_id
        self._actor_role = actor_role
        self._observability = observability
        self._embedder = embedding_provider
        self._session_factory = session_factory
        self.created_run_id: uuid.UUID | None = None

    def handle(self, job: BackgroundJob, session: Session) -> dict[str, Any] | None:
        doc_id = uuid.UUID(str(job.payload_metadata["document_id"]))
        doc_repo = AiDocumentRepository(session, job.firm_id)
        doc = doc_repo.get_by_id(doc_id, for_update=True)
        if doc is None:
            raise NotFoundError("Target document was not found for processing")
        if doc.scan_status != "clean":
            raise PolicyViolationError(
                f"Document scan_status='{doc.scan_status}' is not clean; unscanned files cannot be processed"
            )

        doc.processing_status = "processing"
        session.flush()

        raw_bytes = self._storage.read_bytes(
            doc.storage_key,
            max_bytes=self._settings.max_document_upload_bytes,
            associated_data=f"firm={doc.firm_id}:client={doc.client_id}:sha256={doc.sha256_digest}",
        )
        ocr_doc = self._ocr.extract_document(
            content=raw_bytes,
            mime_type=doc.mime_type,
            filename=doc.original_filename,
            max_pages=self._settings.max_document_pages,
        )
        doc.page_count = ocr_doc.page_count

        ocr_repo = OcrResultRepository(session, job.firm_id)
        ocr_row = ocr_repo.create_result(
            document_id=doc.id,
            background_job_id=job.id,
            provider_name=ocr_doc.provider_name,
            provider_version=ocr_doc.provider_version,
            status=ocr_doc.status,
            page_count=ocr_doc.page_count,
            average_confidence=ocr_doc.average_confidence,
            raw_text_hash=ocr_doc.raw_text_hash,
            normalized_pages=[
                {
                    "page_number": p.page_number,
                    "raw_text": p.raw_text,
                    "average_confidence": str(p.average_confidence),
                    "blocks": [
                        {
                            "text": b.text,
                            "page_number": b.page_number,
                            "confidence": str(b.confidence),
                            "bounding_box": b.bounding_box,
                        }
                        for b in p.blocks
                    ],
                    "tables": [
                        {
                            "page_number": t.page_number,
                            "headers": t.headers,
                            "rows": t.rows,
                        }
                        for t in p.tables
                    ],
                }
                for p in ocr_doc.pages
            ],
            warnings=ocr_doc.warnings,
            processing_ms=ocr_doc.processing_ms,
        )

        # Enforce firm-level external transmission authorization before any outbound LLM call
        policy = assert_external_ai_authorized(
            session,
            firm_id=job.firm_id,
            settings=self._settings,
            model_provider=self._model,
        )
        effective_model = (
            str(policy["approved_model"])
            if policy.get("approved_model")
            else self._settings.ai_extraction_model
        )

        ext_out = extract_financial_document(
            ocr_doc=ocr_doc,
            document_category=doc.document_category,
            model_provider=self._model,
            model_name=effective_model,
            timeout_seconds=self._settings.ai_request_timeout_seconds,
        )
        if ext_out.extraction_method == "hybrid":
            if self._observability is not None:
                self._observability.record_ai_usage(
                    prompt_tokens=ext_out.usage.prompt_tokens,
                    completion_tokens=ext_out.usage.completion_tokens,
                    estimated_cost_usd=ext_out.usage.estimated_cost_usd,
                    success=True,
                )
            logger.info(
                "AI extraction completed (provider=%s, model=%s, prompt_tokens=%s, completion_tokens=%s, cost_usd=%.6f)",
                ext_out.provider_name,
                ext_out.model_name,
                ext_out.usage.prompt_tokens,
                ext_out.usage.completion_tokens,
                ext_out.usage.estimated_cost_usd,
            )

        ext_repo = ExtractionRepository(session, job.firm_id)
        dup_inv = False
        inv_num = ext_out.payload.get("invoice_number")
        if isinstance(inv_num, str) and inv_num.strip():
            dup_inv = ext_repo.has_duplicate_invoice_reference(
                current_document_id=doc.id, invoice_number=inv_num.strip()
            )

        assessment = validate_extraction(
            ocr_doc=ocr_doc,
            extraction=ext_out,
            ocr_review_threshold=self._settings.ocr_confidence_review_threshold,
            extraction_review_threshold=self._settings.ai_extraction_confidence_review_threshold,
            duplicate_reference_exists=dup_inv,
        )

        run_row = ext_repo.create_run(
            document_id=doc.id,
            ocr_result_id=ocr_row.id,
            background_job_id=job.id,
            document_category=ext_out.category,
            provider_name=ext_out.provider_name,
            model_name=ext_out.model_name,
            model_version=ext_out.model_version,
            prompt_version=ext_out.prompt_version,
            schema_version=ext_out.schema_version,
            extraction_method=ext_out.extraction_method,
            status=assessment.status,
            ocr_confidence=assessment.ocr_confidence,
            extraction_confidence=assessment.extraction_confidence,
            validation_passed=assessment.validation_passed,
            validation_summary={
                "findings": [
                    {
                        "code": f.code,
                        "severity": f.severity,
                        "field_path": f.field_path,
                        "message": f.message,
                    }
                    for f in assessment.findings
                ]
            },
            confidence_breakdown=assessment.confidence_breakdown,
            extracted_payload=ext_out.payload,
            requires_human_review=assessment.requires_human_review,
            created_by_membership_id=self._actor_membership_id,
        )
        if self._observability is not None:
            self._observability.record_trace(
                firm_id=job.firm_id,
                actor_membership_id=self._actor_membership_id,
                operation_type="extraction",
                provider_name=ext_out.provider_name,
                model_name=ext_out.model_name,
                model_version=ext_out.model_version,
                prompt_version=ext_out.prompt_version,
                prompt_tokens=ext_out.usage.prompt_tokens,
                completion_tokens=ext_out.usage.completion_tokens,
                estimated_cost_usd=ext_out.usage.estimated_cost_usd,
                status="succeeded" if assessment.validation_passed else "fallback",
                metadata={
                    "document_id": str(doc.id),
                    "document_category": ext_out.category,
                    "extraction_method": ext_out.extraction_method,
                    "requires_human_review": assessment.requires_human_review,
                    "finding_count": len(assessment.findings),
                },
                session=session,
            )

        field_validation_map = {
            f.field_path: (f.severity, f.message)
            for f in assessment.findings
            if f.field_path
        }
        ext_repo.add_fields(
            extraction_run_id=run_row.id,
            document_id=doc.id,
            fields=[
                {
                    "field_path": fld.field_path,
                    "field_label": fld.field_label,
                    "raw_value_text": fld.raw_value_text,
                    "normalized_value_json": fld.normalized_value_json,
                    "value_type": fld.value_type,
                    "currency": fld.currency,
                    "page_number": fld.page_number,
                    "source_snippet": fld.source_snippet,
                    "bounding_box": fld.bounding_box,
                    "extraction_method": fld.extraction_method,
                    "ocr_confidence": fld.ocr_confidence,
                    "extraction_confidence": fld.extraction_confidence,
                    "validation_status": (
                        "failed"
                        if field_validation_map.get(fld.field_path, ("", ""))[0] == "error"
                        else (
                            "warning"
                            if field_validation_map.get(fld.field_path, ("", ""))[0] == "warning"
                            else ("missing" if fld.normalized_value_json is None else "valid")
                        )
                    ),
                    "validation_message": field_validation_map.get(fld.field_path, (None, None))[1],
                }
                for fld in ext_out.fields
            ],
        )

        doc.processing_status = "processed"
        self.created_run_id = run_row.id

        AuditService.record_firm_audit_event(
            session,
            firm_id=job.firm_id,
            actor_user_id=self._actor_user_id,
            actor_membership_id=self._actor_membership_id,
            actor_role=self._actor_role,
            action="document.extraction_completed",
            entity_type="extraction_run",
            entity_id=run_row.id,
            new_state_ref={
                "document_id": str(doc.id),
                "status": run_row.status,
                "validation_passed": run_row.validation_passed,
                "provider_name": run_row.provider_name,
            },
        )
        if self._embedder is not None and self._session_factory is not None:
            self._sync_rag_in_session(session, job.firm_id, doc, run_row)
        return {"extraction_run_id": str(run_row.id)}

    def _sync_rag_in_session(
        self, session: Session, firm_id: uuid.UUID, doc: Any, run_row: Any
    ) -> None:
        assert self._embedder is not None and self._session_factory is not None
        try:
            with session.begin_nested():
                rag_svc = RagIngestionService(
                    session_factory=self._session_factory,
                    settings=self._settings,
                    embedding_provider=self._embedder,
                    observability=self._observability,
                )
                recs = []
                doc_rec = _build_source_record_for_document(session, firm_id, doc)
                if doc_rec is not None:
                    recs.append(doc_rec)
                inv_rec = _build_source_record_for_invoice_run(session, firm_id, run_row)
                if inv_rec is not None:
                    recs.append(inv_rec)
                if recs:
                    rag_svc._index_records_in_session(session, firm_id, recs, force=True)
        except Exception as exc:
            logger.warning(
                "Non-fatal RAG index sync skipped after extraction (%s)",
                type(exc).__name__,
            )


class AiDocumentService:
    """Orchestrates asynchronous OCR/extraction jobs and human review/correction workflows."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        settings: AppSettings,
        storage: LocalFilesystemStorageAdapter,
        ocr_provider: OcrProvider,
        model_provider: ModelProvider,
        job_dispatcher: BackgroundJobDispatcher,
        observability: ObservabilityRegistry | None = None,
        embedding_provider: EmbeddingProvider | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._storage = storage
        self._ocr = ocr_provider
        self._model = model_provider
        self._dispatcher = job_dispatcher
        self._observability = observability
        self._embedder = embedding_provider

    def _build_handler(self, ctx: AuthContext) -> _DocumentExtractionJobHandler:
        return _DocumentExtractionJobHandler(
            settings=self._settings,
            storage=self._storage,
            ocr_provider=self._ocr,
            model_provider=self._model,
            actor_user_id=ctx.user_id,
            actor_membership_id=ctx.active_membership_id,
            actor_role=ctx.active_role_code or "member",
            observability=self._observability,
            embedding_provider=self._embedder,
            session_factory=self._session_factory,
        )

    def trigger_processing(
        self,
        ctx: AuthContext,
        *,
        document_id: uuid.UUID,
        execute_synchronously: bool = True,
    ) -> DocumentProcessTriggerResponse:
        AuthorizationService.authorize(ctx, required_permission="documents:upload")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            doc = AiDocumentRepository(ts, firm_id).get_by_id(document_id, for_update=True)
            if doc is None:
                raise NotFoundError("Document was not found")
            if doc.scan_status != "clean":
                raise PolicyViolationError(
                    f"Cannot process document with scan_status='{doc.scan_status}'; clean AV scan is required"
                )
            assert_external_ai_authorized(
                ts,
                firm_id=firm_id,
                settings=self._settings,
                model_provider=self._model,
            )
            idem_key = f"doc-ai-{doc.id}-{doc.sha256_digest[:16]}"
            if doc.processing_status == "validated":
                doc.processing_status = "queued"
            doc_category = doc.document_category

        job, created_new = self._dispatcher.enqueue(
            firm_id=firm_id,
            job_type="document.ai_extract",
            idempotency_key=idem_key,
            payload_metadata={
                "document_id": str(document_id),
                "document_category": doc_category,
            },
        )

        run_id: uuid.UUID | None = None
        if execute_synchronously and job.status in ("queued", "failed"):
            handler = self._build_handler(ctx)
            self._dispatcher.execute(firm_id=firm_id, job_id=job.id, handler=handler)
            run_id = handler.created_run_id

        with tenant_session(self._session_factory, firm_id) as ts:
            fresh_job = AiDocumentRepository(ts, firm_id).get_job_by_id(job.id)
            assert fresh_job is not None
            if run_id is None:
                runs = ExtractionRepository(ts, firm_id).list_runs_for_document(document_id)
                if runs:
                    run_id = runs[0].id
            return DocumentProcessTriggerResponse(
                job=BackgroundJobStatusResponse.model_validate(fresh_job),
                idempotent_replay=not created_new,
                extraction_run_id=run_id,
            )

    def execute_job(
        self, ctx: AuthContext, *, job_id: uuid.UUID
    ) -> BackgroundJobStatusResponse:
        AuthorizationService.authorize(ctx, required_permission="documents:upload")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            job = AiDocumentRepository(ts, firm_id).get_job_by_id(job_id)
            if job is None:
                raise NotFoundError("Background job was not found")

        handler = self._build_handler(ctx)
        self._dispatcher.execute(firm_id=firm_id, job_id=job_id, handler=handler)

        with tenant_session(self._session_factory, firm_id) as ts:
            fresh = AiDocumentRepository(ts, firm_id).get_job_by_id(job_id)
            assert fresh is not None
            return BackgroundJobStatusResponse.model_validate(fresh)

    def get_job_status(self, ctx: AuthContext, *, job_id: uuid.UUID) -> BackgroundJobStatusResponse:
        AuthorizationService.authorize(ctx, required_permission="documents:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            job = AiDocumentRepository(ts, firm_id).get_job_by_id(job_id)
            if job is None:
                raise NotFoundError("Background job was not found")
            return BackgroundJobStatusResponse.model_validate(job)

    def get_latest_ocr(self, ctx: AuthContext, *, document_id: uuid.UUID) -> OcrResultResponse:
        AuthorizationService.authorize(ctx, required_permission="documents:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            row = OcrResultRepository(ts, firm_id).get_latest_for_document(document_id)
            if row is None:
                raise NotFoundError("OCR result was not found for this document")
            return OcrResultResponse.model_validate(row)

    def get_extraction_run(self, ctx: AuthContext, *, run_id: uuid.UUID) -> ExtractionRunResponse:
        AuthorizationService.authorize(ctx, required_permission="documents:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            run = ExtractionRepository(ts, firm_id).get_run_by_id(run_id)
            if run is None:
                raise NotFoundError("Extraction run was not found")
            return ExtractionRunResponse.model_validate(run)

    def compare_extraction(
        self, ctx: AuthContext, *, run_id: uuid.UUID
    ) -> ExtractionComparisonResponse:
        AuthorizationService.authorize(ctx, required_permission="documents:read")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = ExtractionRepository(ts, firm_id)
            run = repo.get_run_by_id(run_id)
            if run is None:
                raise NotFoundError("Extraction run was not found")
            fields = repo.get_fields(run.id)
            corrs = repo.list_corrections(run.id)
            return ExtractionComparisonResponse(
                run_id=run.id,
                original_extracted_payload=run.extracted_payload,
                effective_payload=run.effective_payload,
                corrections=[ExtractionCorrectionResponse.model_validate(c) for c in corrs],
                fields=[ExtractedFieldResponse.model_validate(f) for f in fields],
            )

    def apply_corrections(
        self,
        ctx: AuthContext,
        *,
        run_id: uuid.UUID,
        payload: ExtractionCorrectionRequest,
    ) -> ExtractionComparisonResponse:
        AuthorizationService.authorize_any(
            ctx,
            required_permissions=(
                "exceptions:investigate",
                "reconciliation:run",
                "adjustments:approve",
            ),
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = ExtractionRepository(ts, firm_id)
            run = repo.get_run_by_id(run_id, for_update=True)
            if run is None:
                raise NotFoundError("Extraction run was not found")
            if run.status == "approved":
                raise ConflictError("Approved extraction runs cannot be modified")
            if run.version != payload.version:
                raise ConflictError("Extraction run version conflict")

            db_fields = repo.get_fields(run.id)
            field_by_path = {f.field_path: f for f in db_fields}
            updated_effective = dict(run.effective_payload)
            corrected_paths_now: set[str] = set()
            corrected_meta: dict[str, tuple[str | None, str]] = {}

            for item in payload.corrections:
                path = item.field_path.strip()
                corrected_paths_now.add(path)
                orig_val, normalized_val, raw_txt, prov_type = normalize_and_apply_correction(
                    category=run.document_category,
                    effective_payload=updated_effective,
                    field_path=path,
                    corrected_value=item.corrected_value,
                )
                corrected_meta[path] = (raw_txt, prov_type)
                matched_field = field_by_path.get(path)
                repo.add_correction(
                    extraction_run_id=run.id,
                    extracted_field_id=matched_field.id if matched_field else None,
                    field_path=path,
                    original_value_json=orig_val,
                    corrected_value_json=normalized_val,
                    correction_reason=item.correction_reason,
                    corrected_by_membership_id=ctx.active_membership_id,
                )

            all_corrected_paths = corrected_paths_now | {
                c.field_path for c in repo.list_corrections(run.id)
            }
            ocr_row = OcrResultRepository(ts, firm_id).get_latest_for_document(run.document_id)
            if ocr_row is not None:
                pages = [
                    OcrPage(
                        page_number=int(p["page_number"]),
                        raw_text=str(p.get("raw_text", "")),
                        blocks=[
                            OcrTextBlock(
                                text=str(b["text"]),
                                page_number=int(b["page_number"]),
                                confidence=Decimal(str(b["confidence"])),
                                bounding_box=b.get("bounding_box"),
                            )
                            for b in p.get("blocks", [])
                        ],
                        tables=[
                            OcrTable(
                                page_number=int(t["page_number"]),
                                headers=list(t.get("headers", [])),
                                rows=list(t.get("rows", [])),
                            )
                            for t in p.get("tables", [])
                        ],
                        average_confidence=Decimal(str(p.get("average_confidence", "1.0000"))),
                    )
                    for p in ocr_row.normalized_pages
                ]
                ocr_doc = OcrNormalizedDocument(
                    provider_name=ocr_row.provider_name,
                    provider_version=ocr_row.provider_version,
                    status=ocr_row.status,
                    page_count=ocr_row.page_count,
                    average_confidence=ocr_row.average_confidence or Decimal("0.0000"),
                    raw_text="\n".join(p.raw_text for p in pages),
                    raw_text_hash=ocr_row.raw_text_hash,
                    pages=pages,
                    warnings=list(ocr_row.warnings or []),
                    processing_ms=ocr_row.processing_ms,
                )
            else:
                ocr_doc = OcrNormalizedDocument(
                    provider_name="stored",
                    provider_version="stored",
                    status="completed",
                    page_count=1,
                    average_confidence=run.ocr_confidence or Decimal("0.0000"),
                    raw_text="",
                    raw_text_hash="0" * 64,
                    pages=[],
                    warnings=[],
                    processing_ms=0,
                )

            reval_fields: list[FieldProvenanceRecord] = []
            seen_reval_paths: set[str] = set()
            for db_fld in db_fields:
                seen_reval_paths.add(db_fld.field_path)
                if db_fld.field_path in all_corrected_paths:
                    eff_val = get_payload_value_by_path(updated_effective, db_fld.field_path)
                    if db_fld.value_type == "decimal":
                        if eff_val is None or eff_val == "":
                            raw_txt = None
                            norm_val = None
                        else:
                            parsed_dec = _parse_decimal(str(eff_val))
                            norm_val = str(parsed_dec) if parsed_dec is not None else None
                            raw_txt = (
                                corrected_meta[db_fld.field_path][0]
                                if db_fld.field_path in corrected_meta
                                else str(eff_val)
                            )
                    else:
                        raw_txt = (
                            corrected_meta[db_fld.field_path][0]
                            if db_fld.field_path in corrected_meta
                            else db_fld.raw_value_text
                        )
                        norm_val = eff_val
                    ext_conf = (
                        (db_fld.ocr_confidence or Decimal("1.0000"))
                        if norm_val is not None
                        else Decimal("0.0000")
                    )
                else:
                    raw_txt = db_fld.raw_value_text
                    norm_val = db_fld.normalized_value_json
                    ext_conf = db_fld.extraction_confidence

                reval_fields.append(
                    FieldProvenanceRecord(
                        field_path=db_fld.field_path,
                        field_label=db_fld.field_label,
                        raw_value_text=raw_txt,
                        normalized_value_json=norm_val,
                        value_type=db_fld.value_type,
                        currency=db_fld.currency,
                        page_number=db_fld.page_number,
                        source_snippet=db_fld.source_snippet,
                        bounding_box=db_fld.bounding_box,
                        extraction_method=db_fld.extraction_method,
                        ocr_confidence=db_fld.ocr_confidence,
                        extraction_confidence=ext_conf,
                    )
                )

            for path in sorted(all_corrected_paths - seen_reval_paths):
                eff_val = get_payload_value_by_path(updated_effective, path)
                raw_txt, prov_type = corrected_meta.get(
                    path, (str(eff_val) if eff_val is not None else None, "string")
                )
                reval_fields.append(
                    FieldProvenanceRecord(
                        field_path=path,
                        field_label=path,
                        raw_value_text=raw_txt,
                        normalized_value_json=eff_val,
                        value_type=prov_type,
                        currency=updated_effective.get("currency") if prov_type == "decimal" else None,
                        page_number=None,
                        source_snippet=raw_txt,
                        bounding_box=None,
                        extraction_method="human_correction",
                        ocr_confidence=None,
                        extraction_confidence=(
                            ocr_doc.average_confidence if eff_val is not None else Decimal("0.0000")
                        ),
                    )
                )

            sec = sanitize_untrusted_text(ocr_doc.raw_text)
            reval_extraction = ExtractionOutput(
                category=run.document_category,
                payload=updated_effective,
                fields=reval_fields,
                extraction_method=run.extraction_method,
                provider_name=run.provider_name,
                model_name=run.model_name,
                model_version=run.model_version,
                prompt_version=run.prompt_version,
                schema_version=run.schema_version,
                injection_signals=sec.injection_signals,
                untrusted_input_isolated=run.untrusted_input_isolated,
            )
            dup_inv = False
            inv_num = updated_effective.get("invoice_number")
            if isinstance(inv_num, str) and inv_num.strip():
                dup_inv = repo.has_duplicate_invoice_reference(
                    current_document_id=run.document_id, invoice_number=inv_num.strip()
                )
            assessment = validate_extraction(
                ocr_doc=ocr_doc,
                extraction=reval_extraction,
                ocr_review_threshold=self._settings.ocr_confidence_review_threshold,
                extraction_review_threshold=self._settings.ai_extraction_confidence_review_threshold,
                duplicate_reference_exists=dup_inv,
            )

            run.effective_payload = updated_effective
            run.validation_passed = assessment.validation_passed
            run.validation_summary = {
                "findings": [
                    {
                        "code": f.code,
                        "severity": f.severity,
                        "field_path": f.field_path,
                        "message": f.message,
                    }
                    for f in assessment.findings
                ]
            }
            run.confidence_breakdown = assessment.confidence_breakdown
            run.extraction_confidence = assessment.extraction_confidence
            run.status = assessment.status
            run.requires_human_review = assessment.requires_human_review
            ts.flush()

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="extraction.fields_corrected",
                entity_type="extraction_run",
                entity_id=run.id,
                new_state_ref={
                    "corrected_paths": [c.field_path for c in payload.corrections],
                    "version": run.version,
                },
            )
            if self._embedder is not None:
                try:
                    with ts.begin_nested():
                        inv_rec = _build_source_record_for_invoice_run(ts, firm_id, run)
                        if inv_rec is not None:
                            RagIngestionService(
                                session_factory=self._session_factory,
                                settings=self._settings,
                                embedding_provider=self._embedder,
                                observability=self._observability,
                            )._index_records_in_session(ts, firm_id, [inv_rec], force=True)
                except Exception as exc:
                    logger.warning(
                        "Non-fatal RAG re-index skipped after correction (%s)",
                        type(exc).__name__,
                    )
        return self.compare_extraction(ctx, run_id=run_id)

    def submit_review_decision(
        self,
        ctx: AuthContext,
        *,
        run_id: uuid.UUID,
        payload: ExtractionReviewDecisionRequest,
    ) -> ExtractionRunResponse:
        AuthorizationService.authorize_any(
            ctx, required_permissions=("close:signoff", "adjustments:approve")
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = ExtractionRepository(ts, firm_id)
            run = repo.get_run_by_id(run_id, for_update=True)
            if run is None:
                raise NotFoundError("Extraction run was not found")
            if run.status == "approved":
                raise ConflictError("Extraction run is already approved and locked")
            if run.version != payload.version:
                raise ConflictError("Extraction run version conflict")

            if payload.decision == "approved":
                if not run.validation_passed or run.status == "validation_failed":
                    raise ConflictError(
                        "Extraction run cannot be approved while deterministic validation has failed"
                    )
                if (
                    run.created_by_membership_id is not None
                    and run.created_by_membership_id == ctx.active_membership_id
                ):
                    raise PolicyViolationError(
                        "Separation of duties prohibits approving an extraction initiated by the same membership"
                    )
                corrections = repo.list_corrections(run.id)
                if any(
                    c.corrected_by_membership_id == ctx.active_membership_id
                    for c in corrections
                ):
                    raise PolicyViolationError(
                        "Separation of duties prohibits approving an extraction corrected by the same membership"
                    )

            prev_status = run.status
            run.status = payload.decision
            run.reviewed_by_membership_id = ctx.active_membership_id
            run.reviewed_at = datetime.now(timezone.utc)
            run.review_notes = payload.review_notes
            run.requires_human_review = False
            ts.flush()
            ts.refresh(run)

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "partner_approver",
                action=f"extraction.review.{payload.decision}",
                entity_type="extraction_run",
                entity_id=run.id,
                previous_state_ref={"status": prev_status},
                new_state_ref={"status": run.status, "version": run.version},
            )
            if payload.decision == "rejected":
                RagDocumentRepository(ts, firm_id).soft_delete_source(
                    source_type="invoice", source_id=run.id
                )
            elif self._embedder is not None:
                try:
                    with ts.begin_nested():
                        inv_rec = _build_source_record_for_invoice_run(ts, firm_id, run)
                        if inv_rec is not None:
                            RagIngestionService(
                                session_factory=self._session_factory,
                                settings=self._settings,
                                embedding_provider=self._embedder,
                                observability=self._observability,
                            )._index_records_in_session(ts, firm_id, [inv_rec], force=True)
                except Exception as exc:
                    logger.warning(
                        "Non-fatal RAG re-index skipped after review (%s)",
                        type(exc).__name__,
                    )
            return ExtractionRunResponse.model_validate(run)
