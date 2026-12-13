"""Versioned /api/v1/ai endpoints for OCR, extraction, review, exception intelligence, and reconciliation suggestions."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, status

from app.api.dependencies import (
    get_ai_document_service,
    get_ai_intelligence_service,
    get_ai_policy_service,
    get_current_auth,
    require_any_permission,
    require_permission,
)
from app.schemas.ai import (
    AiAnalysisResultResponse,
    AiAnalysisReviewRequest,
    AiProviderStatusResponse,
    BackgroundJobStatusResponse,
    DocumentProcessTriggerRequest,
    DocumentProcessTriggerResponse,
    ExceptionIntelligenceRequest,
    ExtractionComparisonResponse,
    ExtractionCorrectionRequest,
    ExtractionReviewDecisionRequest,
    ExtractionRunResponse,
    FirmAiPolicyResponse,
    FirmAiPolicyUpdateRequest,
    OcrResultResponse,
    ReconciliationAssistRequest,
)
from app.schemas.common import ApiEnvelope
from app.services.ai_document_service import AiDocumentService
from app.services.ai_intelligence_service import AiIntelligenceService
from app.services.ai_policy_service import AiPolicyService
from app.services.auth_service import AuthContext

router = APIRouter(prefix="/ai", tags=["AI Document Intelligence"])


@router.get(
    "/providers/status",
    response_model=ApiEnvelope[AiProviderStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Inspect sanitized OCR, antivirus, and AI model provider availability",
)
def get_provider_status(
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: AiIntelligenceService = Depends(get_ai_intelligence_service),
) -> ApiEnvelope[AiProviderStatusResponse]:
    return ApiEnvelope(data=service.get_provider_status(ctx))


@router.get(
    "/policy",
    response_model=ApiEnvelope[FirmAiPolicyResponse],
    status_code=status.HTTP_200_OK,
    summary="Inspect firm-level external AI data transmission authorization policy",
)
def get_firm_ai_policy(
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: AiPolicyService = Depends(get_ai_policy_service),
) -> ApiEnvelope[FirmAiPolicyResponse]:
    return ApiEnvelope(data=service.get_policy(ctx))


@router.put(
    "/policy",
    response_model=ApiEnvelope[FirmAiPolicyResponse],
    status_code=status.HTTP_200_OK,
    summary="Explicitly authorize or revoke external AI transmission for the active firm",
)
def update_firm_ai_policy(
    payload: FirmAiPolicyUpdateRequest,
    ctx: AuthContext = Depends(require_any_permission("users:manage", "retention:manage")),
    service: AiPolicyService = Depends(get_ai_policy_service),
) -> ApiEnvelope[FirmAiPolicyResponse]:
    return ApiEnvelope(data=service.update_policy(ctx, payload))


@router.post(
    "/documents/{document_id}/process",
    response_model=ApiEnvelope[DocumentProcessTriggerResponse],
    status_code=status.HTTP_202_ACCEPTED,
    summary="Enqueue idempotent OCR, extraction, and validation job for an AV-clean document",
)
def process_document(
    document_id: uuid.UUID,
    payload: DocumentProcessTriggerRequest | None = None,
    ctx: AuthContext = Depends(require_permission("documents:upload")),
    service: AiDocumentService = Depends(get_ai_document_service),
) -> ApiEnvelope[DocumentProcessTriggerResponse]:
    body = payload or DocumentProcessTriggerRequest()
    res = service.trigger_processing(
        ctx,
        document_id=document_id,
        execute_synchronously=body.execute_synchronously,
    )
    return ApiEnvelope(data=res)


@router.get(
    "/jobs/{job_id}",
    response_model=ApiEnvelope[BackgroundJobStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve background AI document processing job status",
)
def get_ai_job_status(
    job_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("documents:read")),
    service: AiDocumentService = Depends(get_ai_document_service),
) -> ApiEnvelope[BackgroundJobStatusResponse]:
    return ApiEnvelope(data=service.get_job_status(ctx, job_id=job_id))


@router.post(
    "/jobs/{job_id}/execute",
    response_model=ApiEnvelope[BackgroundJobStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Execute or retry a queued/failed background AI extraction job",
)
def execute_ai_job(
    job_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("documents:upload")),
    service: AiDocumentService = Depends(get_ai_document_service),
) -> ApiEnvelope[BackgroundJobStatusResponse]:
    return ApiEnvelope(data=service.execute_job(ctx, job_id=job_id))


@router.get(
    "/documents/{document_id}/ocr",
    response_model=ApiEnvelope[OcrResultResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve latest normalized OCR output and confidence metrics",
)
def get_document_ocr(
    document_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("documents:read")),
    service: AiDocumentService = Depends(get_ai_document_service),
) -> ApiEnvelope[OcrResultResponse]:
    return ApiEnvelope(data=service.get_latest_ocr(ctx, document_id=document_id))


@router.get(
    "/extractions/{run_id}",
    response_model=ApiEnvelope[ExtractionRunResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve extraction run status, validation findings, and confidence breakdown",
)
def get_extraction_run(
    run_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("documents:read")),
    service: AiDocumentService = Depends(get_ai_document_service),
) -> ApiEnvelope[ExtractionRunResponse]:
    return ApiEnvelope(data=service.get_extraction_run(ctx, run_id=run_id))


@router.get(
    "/extractions/{run_id}/compare",
    response_model=ApiEnvelope[ExtractionComparisonResponse],
    status_code=status.HTTP_200_OK,
    summary="Compare original AI output, human corrections, and field-level provenance",
)
def compare_extraction_run(
    run_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("documents:read")),
    service: AiDocumentService = Depends(get_ai_document_service),
) -> ApiEnvelope[ExtractionComparisonResponse]:
    return ApiEnvelope(data=service.compare_extraction(ctx, run_id=run_id))


@router.post(
    "/extractions/{run_id}/corrections",
    response_model=ApiEnvelope[ExtractionComparisonResponse],
    status_code=status.HTTP_200_OK,
    summary="Record append-only human corrections without overwriting original AI output",
)
def correct_extraction_fields(
    run_id: uuid.UUID,
    payload: ExtractionCorrectionRequest,
    ctx: AuthContext = Depends(
        require_any_permission(
            "exceptions:investigate", "reconciliation:run", "adjustments:approve"
        )
    ),
    service: AiDocumentService = Depends(get_ai_document_service),
) -> ApiEnvelope[ExtractionComparisonResponse]:
    return ApiEnvelope(
        data=service.apply_corrections(ctx, run_id=run_id, payload=payload)
    )


@router.post(
    "/extractions/{run_id}/review",
    response_model=ApiEnvelope[ExtractionRunResponse],
    status_code=status.HTTP_200_OK,
    summary="Approve or reject a human-reviewed extraction run (SoD enforced)",
)
def review_extraction_run(
    run_id: uuid.UUID,
    payload: ExtractionReviewDecisionRequest,
    ctx: AuthContext = Depends(
        require_any_permission("close:signoff", "adjustments:approve")
    ),
    service: AiDocumentService = Depends(get_ai_document_service),
) -> ApiEnvelope[ExtractionRunResponse]:
    return ApiEnvelope(
        data=service.submit_review_decision(ctx, run_id=run_id, payload=payload)
    )


@router.post(
    "/exception-intelligence",
    response_model=ApiEnvelope[AiAnalysisResultResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Run advisory deterministic & AI exception intelligence (read-only over ledger)",
)
def run_exception_intelligence(
    payload: ExceptionIntelligenceRequest,
    ctx: AuthContext = Depends(require_permission("exceptions:investigate")),
    service: AiIntelligenceService = Depends(get_ai_intelligence_service),
) -> ApiEnvelope[AiAnalysisResultResponse]:
    return ApiEnvelope(data=service.analyze_exception_intelligence(ctx, payload))


@router.post(
    "/reconciliation-suggestions",
    response_model=ApiEnvelope[AiAnalysisResultResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Generate deterministic-first and fuzzy reconciliation match candidates (advisory)",
)
def suggest_reconciliation_matches(
    payload: ReconciliationAssistRequest,
    ctx: AuthContext = Depends(require_permission("reconciliation:run")),
    service: AiIntelligenceService = Depends(get_ai_intelligence_service),
) -> ApiEnvelope[AiAnalysisResultResponse]:
    return ApiEnvelope(data=service.suggest_reconciliations(ctx, payload))


@router.post(
    "/analyses/{analysis_id}/review",
    response_model=ApiEnvelope[AiAnalysisResultResponse],
    status_code=status.HTTP_200_OK,
    summary="Acknowledge or dismiss an advisory AI analysis result",
)
def review_ai_analysis(
    analysis_id: uuid.UUID,
    payload: AiAnalysisReviewRequest,
    ctx: AuthContext = Depends(require_permission("reconciliation:read")),
    service: AiIntelligenceService = Depends(get_ai_intelligence_service),
) -> ApiEnvelope[AiAnalysisResultResponse]:
    return ApiEnvelope(
        data=service.review_analysis(ctx, analysis_id=analysis_id, payload=payload)
    )
