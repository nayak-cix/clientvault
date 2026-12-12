"""Tenant-scoped repositories for Phase 5 OCR provenance, extraction runs, corrections, and advisory analysis."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models.accounting import AccountingPeriod, Transaction
from app.db.models.ai import (
    AiAnalysisResult,
    DocumentOcrResult,
    ExtractedField,
    ExtractionCorrection,
    ExtractionRun,
)
from app.db.models.governance import BackgroundJob
from app.db.models.operations import Document, EvidenceLink, ExceptionRecord
from app.repositories.base import TenantScopedRepository


class AiDocumentRepository(TenantScopedRepository[Document]):
    """Document queries extended for ingestion deduplication and job status lookups."""

    model = Document

    def get_by_id(self, document_id: uuid.UUID, *, for_update: bool = False) -> Document | None:
        stmt = select(Document).where(
            Document.firm_id == self.firm_id,
            Document.id == document_id,
            Document.deleted_at.is_(None),
        )
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def get_active_by_sha256(
        self, *, client_id: uuid.UUID, sha256_digest: str
    ) -> Document | None:
        return self.session.execute(
            select(Document).where(
                Document.firm_id == self.firm_id,
                Document.client_id == client_id,
                Document.sha256_digest == sha256_digest,
                Document.deleted_at.is_(None),
            )
        ).scalars().first()

    def get_job_by_id(self, job_id: uuid.UUID) -> BackgroundJob | None:
        return self.session.execute(
            select(BackgroundJob).where(
                BackgroundJob.firm_id == self.firm_id,
                BackgroundJob.id == job_id,
            )
        ).scalar_one_or_none()


class OcrResultRepository(TenantScopedRepository[DocumentOcrResult]):
    model = DocumentOcrResult

    def create_result(
        self,
        *,
        document_id: uuid.UUID,
        background_job_id: uuid.UUID | None,
        provider_name: str,
        provider_version: str,
        status: str,
        page_count: int,
        average_confidence: Decimal | None,
        raw_text_hash: str,
        normalized_pages: list[dict[str, Any]],
        warnings: list[str],
        processing_ms: int,
    ) -> DocumentOcrResult:
        row = DocumentOcrResult(
            firm_id=self.firm_id,
            document_id=document_id,
            background_job_id=background_job_id,
            provider_name=provider_name,
            provider_version=provider_version,
            status=status,
            page_count=page_count,
            average_confidence=average_confidence,
            raw_text_hash=raw_text_hash,
            normalized_pages=normalized_pages,
            warnings=warnings,
            processing_ms=processing_ms,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def get_latest_for_document(self, document_id: uuid.UUID) -> DocumentOcrResult | None:
        return self.session.execute(
            select(DocumentOcrResult)
            .where(
                DocumentOcrResult.firm_id == self.firm_id,
                DocumentOcrResult.document_id == document_id,
            )
            .order_by(DocumentOcrResult.created_at.desc())
        ).scalars().first()


class ExtractionRepository(TenantScopedRepository[ExtractionRun]):
    model = ExtractionRun

    def get_run_by_id(
        self, run_id: uuid.UUID, *, for_update: bool = False
    ) -> ExtractionRun | None:
        stmt = select(ExtractionRun).where(
            ExtractionRun.firm_id == self.firm_id,
            ExtractionRun.id == run_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def list_runs_for_document(self, document_id: uuid.UUID) -> list[ExtractionRun]:
        return list(
            self.session.execute(
                select(ExtractionRun)
                .where(
                    ExtractionRun.firm_id == self.firm_id,
                    ExtractionRun.document_id == document_id,
                )
                .order_by(ExtractionRun.created_at.desc())
            ).scalars()
        )

    def create_run(
        self,
        *,
        document_id: uuid.UUID,
        ocr_result_id: uuid.UUID | None,
        background_job_id: uuid.UUID | None,
        document_category: str,
        provider_name: str,
        model_name: str,
        model_version: str,
        prompt_version: str,
        schema_version: str,
        extraction_method: str,
        status: str,
        ocr_confidence: Decimal | None,
        extraction_confidence: Decimal | None,
        validation_passed: bool,
        validation_summary: dict[str, Any],
        confidence_breakdown: dict[str, Any],
        extracted_payload: dict[str, Any],
        requires_human_review: bool,
        created_by_membership_id: uuid.UUID | None,
    ) -> ExtractionRun:
        run = ExtractionRun(
            firm_id=self.firm_id,
            document_id=document_id,
            ocr_result_id=ocr_result_id,
            background_job_id=background_job_id,
            document_category=document_category,
            provider_name=provider_name,
            model_name=model_name,
            model_version=model_version,
            prompt_version=prompt_version,
            schema_version=schema_version,
            extraction_method=extraction_method,
            status=status,
            ocr_confidence=ocr_confidence,
            extraction_confidence=extraction_confidence,
            validation_passed=validation_passed,
            validation_summary=validation_summary,
            confidence_breakdown=confidence_breakdown,
            extracted_payload=extracted_payload,
            effective_payload=dict(extracted_payload),
            untrusted_input_isolated=True,
            requires_human_review=requires_human_review,
            created_by_membership_id=created_by_membership_id,
        )
        self.session.add(run)
        self.session.flush()
        return run

    def add_fields(
        self,
        *,
        extraction_run_id: uuid.UUID,
        document_id: uuid.UUID,
        fields: list[dict[str, Any]],
    ) -> list[ExtractedField]:
        created: list[ExtractedField] = []
        for item in fields:
            row = ExtractedField(
                firm_id=self.firm_id,
                extraction_run_id=extraction_run_id,
                document_id=document_id,
                **item,
            )
            self.session.add(row)
            created.append(row)
        self.session.flush()
        return created

    def get_fields(self, extraction_run_id: uuid.UUID) -> list[ExtractedField]:
        return list(
            self.session.execute(
                select(ExtractedField)
                .where(
                    ExtractedField.firm_id == self.firm_id,
                    ExtractedField.extraction_run_id == extraction_run_id,
                )
                .order_by(ExtractedField.created_at.asc(), ExtractedField.field_path.asc())
            ).scalars()
        )

    def add_correction(
        self,
        *,
        extraction_run_id: uuid.UUID,
        extracted_field_id: uuid.UUID | None,
        field_path: str,
        original_value_json: Any,
        corrected_value_json: Any,
        correction_reason: str,
        corrected_by_membership_id: uuid.UUID,
    ) -> ExtractionCorrection:
        corr = ExtractionCorrection(
            firm_id=self.firm_id,
            extraction_run_id=extraction_run_id,
            extracted_field_id=extracted_field_id,
            field_path=field_path,
            original_value_json=original_value_json,
            corrected_value_json=corrected_value_json,
            correction_reason=correction_reason.strip(),
            corrected_by_membership_id=corrected_by_membership_id,
        )
        self.session.add(corr)
        self.session.flush()
        return corr

    def list_corrections(self, extraction_run_id: uuid.UUID) -> list[ExtractionCorrection]:
        return list(
            self.session.execute(
                select(ExtractionCorrection)
                .where(
                    ExtractionCorrection.firm_id == self.firm_id,
                    ExtractionCorrection.extraction_run_id == extraction_run_id,
                )
                .order_by(ExtractionCorrection.created_at.asc())
            ).scalars()
        )

    def has_duplicate_invoice_reference(
        self,
        *,
        current_document_id: uuid.UUID,
        invoice_number: str,
    ) -> bool:
        count = self.session.execute(
            select(func.count(ExtractionRun.id)).where(
                ExtractionRun.firm_id == self.firm_id,
                ExtractionRun.document_id != current_document_id,
                ExtractionRun.status != "rejected",
                ExtractionRun.effective_payload["invoice_number"].astext == invoice_number,
            )
        ).scalar_one()
        return int(count) > 0


class AiAnalysisRepository(TenantScopedRepository[AiAnalysisResult]):
    model = AiAnalysisResult

    def create_analysis(
        self,
        *,
        client_id: uuid.UUID,
        period_id: uuid.UUID | None,
        analysis_kind: str,
        target_entity_type: str,
        target_entity_id: uuid.UUID | None,
        provider_name: str,
        model_name: str,
        prompt_version: str,
        deterministic_findings: list[dict[str, Any]],
        ai_hypotheses: list[dict[str, Any]],
        candidate_matches: list[dict[str, Any]],
        evidence_refs: list[dict[str, Any]],
        created_by_membership_id: uuid.UUID | None,
    ) -> AiAnalysisResult:
        row = AiAnalysisResult(
            firm_id=self.firm_id,
            client_id=client_id,
            period_id=period_id,
            analysis_kind=analysis_kind,
            target_entity_type=target_entity_type,
            target_entity_id=target_entity_id,
            provider_name=provider_name,
            model_name=model_name,
            prompt_version=prompt_version,
            advisory_only=True,
            untrusted_input_isolated=True,
            deterministic_findings=deterministic_findings,
            ai_hypotheses=ai_hypotheses,
            candidate_matches=candidate_matches,
            evidence_refs=evidence_refs,
            review_status="pending_review",
            created_by_membership_id=created_by_membership_id,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def get_by_id(
        self, analysis_id: uuid.UUID, *, for_update: bool = False
    ) -> AiAnalysisResult | None:
        stmt = select(AiAnalysisResult).where(
            AiAnalysisResult.firm_id == self.firm_id,
            AiAnalysisResult.id == analysis_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()
