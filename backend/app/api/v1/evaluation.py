"""Phase 4 versioned /api/v1/ai/evaluations & /api/v1/ai/observability endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import (
    get_current_auth,
    get_evaluation_service,
    get_pagination_params,
)
from app.schemas.common import ApiEnvelope, PageMeta, PaginatedResponse, PaginationParams
from app.schemas.evaluation import (
    AiExecutionTraceResponse,
    EvalDimension,
    EvaluationCaseCreateRequest,
    EvaluationCaseResponse,
    EvaluationCaseResultResponse,
    EvaluationDatasetCreateRequest,
    EvaluationDatasetDetailResponse,
    EvaluationDatasetResponse,
    EvaluationDatasetSeedRequest,
    EvaluationRunCompareResponse,
    EvaluationRunDetailResponse,
    EvaluationRunResponse,
    EvaluationRunStartRequest,
    ObservabilityMetricsResponse,
    TraceOperationType,
    TraceStatus,
)
from app.services.auth_service import AuthContext
from app.services.evaluation_service import EvaluationService

eval_router = APIRouter(prefix="/ai/evaluations", tags=["AI Evaluation"])
obs_router = APIRouter(prefix="/ai/observability", tags=["AI Observability"])


@eval_router.post(
    "/datasets",
    response_model=ApiEnvelope[EvaluationDatasetDetailResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create a new versioned evaluation dataset with optional ground-truth cases",
)
def create_dataset(
    payload: EvaluationDatasetCreateRequest,
    ctx: AuthContext = Depends(get_current_auth),
    service: EvaluationService = Depends(get_evaluation_service),
) -> ApiEnvelope[EvaluationDatasetDetailResponse]:
    ds, cases = service.create_dataset(
        ctx,
        dataset_key=payload.dataset_key,
        dimension=payload.dimension,
        title=payload.title,
        description=payload.description,
        metadata_json=payload.metadata_json,
        cases=[c.model_dump() for c in payload.cases],
    )
    return ApiEnvelope(
        data=EvaluationDatasetDetailResponse(
            dataset=EvaluationDatasetResponse.model_validate(ds),
            cases=[EvaluationCaseResponse.model_validate(c) for c in cases],
        )
    )


@eval_router.post(
    "/datasets/seed",
    response_model=ApiEnvelope[EvaluationDatasetDetailResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Seed a versioned built-in deterministic benchmark dataset for an evaluation dimension",
)
def seed_builtin_dataset(
    payload: EvaluationDatasetSeedRequest,
    ctx: AuthContext = Depends(get_current_auth),
    service: EvaluationService = Depends(get_evaluation_service),
) -> ApiEnvelope[EvaluationDatasetDetailResponse]:
    ds, cases = service.seed_builtin_dataset(
        ctx, dimension=payload.dimension, dataset_key=payload.dataset_key
    )
    return ApiEnvelope(
        data=EvaluationDatasetDetailResponse(
            dataset=EvaluationDatasetResponse.model_validate(ds),
            cases=[EvaluationCaseResponse.model_validate(c) for c in cases],
        )
    )


@eval_router.get(
    "/datasets",
    response_model=PaginatedResponse[EvaluationDatasetResponse],
    status_code=status.HTTP_200_OK,
    summary="List versioned evaluation datasets within the active firm",
)
def list_datasets(
    dimension: EvalDimension | None = Query(default=None),
    dataset_status: str | None = Query(default=None, alias="status"),
    pagination: PaginationParams = Depends(get_pagination_params),
    ctx: AuthContext = Depends(get_current_auth),
    service: EvaluationService = Depends(get_evaluation_service),
) -> PaginatedResponse[EvaluationDatasetResponse]:
    rows, total = service.list_datasets(
        ctx,
        dimension=dimension,
        status=dataset_status,
        offset=pagination.offset,
        limit=pagination.limit,
    )
    total_pages = (total + pagination.page_size - 1) // pagination.page_size if total else 0
    return PaginatedResponse(
        data=[EvaluationDatasetResponse.model_validate(r) for r in rows],
        pagination=PageMeta(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
            total_pages=total_pages,
        ),
    )


@eval_router.get(
    "/datasets/{dataset_id}",
    response_model=ApiEnvelope[EvaluationDatasetDetailResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve a versioned evaluation dataset and its ground-truth cases",
)
def get_dataset(
    dataset_id: uuid.UUID,
    ctx: AuthContext = Depends(get_current_auth),
    service: EvaluationService = Depends(get_evaluation_service),
) -> ApiEnvelope[EvaluationDatasetDetailResponse]:
    ds, cases = service.get_dataset_with_cases(ctx, dataset_id=dataset_id)
    return ApiEnvelope(
        data=EvaluationDatasetDetailResponse(
            dataset=EvaluationDatasetResponse.model_validate(ds),
            cases=[EvaluationCaseResponse.model_validate(c) for c in cases],
        )
    )


@eval_router.post(
    "/datasets/{dataset_id}/cases",
    response_model=ApiEnvelope[EvaluationCaseResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Add a ground-truth or adversarial test case to a dataset version",
)
def add_case(
    dataset_id: uuid.UUID,
    payload: EvaluationCaseCreateRequest,
    ctx: AuthContext = Depends(get_current_auth),
    service: EvaluationService = Depends(get_evaluation_service),
) -> ApiEnvelope[EvaluationCaseResponse]:
    row = service.add_case(
        ctx,
        dataset_id=dataset_id,
        case_key=payload.case_key,
        title=payload.title,
        input_payload=payload.input_payload,
        expected_output=payload.expected_output,
        grading_mode=payload.grading_mode,
        tags=payload.tags,
    )
    return ApiEnvelope(data=EvaluationCaseResponse.model_validate(row))


@eval_router.post(
    "/runs",
    response_model=ApiEnvelope[EvaluationRunDetailResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Execute a reproducible evaluation run against a versioned dataset and check regression gates",
)
def start_evaluation_run(
    payload: EvaluationRunStartRequest,
    ctx: AuthContext = Depends(get_current_auth),
    service: EvaluationService = Depends(get_evaluation_service),
) -> ApiEnvelope[EvaluationRunDetailResponse]:
    run, results = service.start_evaluation_run(
        ctx,
        dataset_id=payload.dataset_id,
        provider_name=payload.provider_name,
        model_name=payload.model_name,
        model_version=payload.model_version,
        prompt_version=payload.prompt_version,
        tool_version=payload.tool_version,
        methodology=payload.methodology,
        baseline_run_id=payload.baseline_run_id,
        regression_tolerance=payload.regression_tolerance,
        min_pass_rate=payload.min_pass_rate,
        max_hallucination_rate=payload.max_hallucination_rate,
    )
    return ApiEnvelope(
        data=EvaluationRunDetailResponse(
            run=EvaluationRunResponse.model_validate(run),
            results=[EvaluationCaseResultResponse.model_validate(r) for r in results],
        )
    )


@eval_router.get(
    "/runs",
    response_model=PaginatedResponse[EvaluationRunResponse],
    status_code=status.HTTP_200_OK,
    summary="List historical evaluation runs within the active firm",
)
def list_evaluation_runs(
    dimension: EvalDimension | None = Query(default=None),
    dataset_id: uuid.UUID | None = Query(default=None),
    regression_detected: bool | None = Query(default=None),
    pagination: PaginationParams = Depends(get_pagination_params),
    ctx: AuthContext = Depends(get_current_auth),
    service: EvaluationService = Depends(get_evaluation_service),
) -> PaginatedResponse[EvaluationRunResponse]:
    rows, total = service.list_runs(
        ctx,
        dimension=dimension,
        dataset_id=dataset_id,
        regression_detected=regression_detected,
        offset=pagination.offset,
        limit=pagination.limit,
    )
    total_pages = (total + pagination.page_size - 1) // pagination.page_size if total else 0
    return PaginatedResponse(
        data=[EvaluationRunResponse.model_validate(r) for r in rows],
        pagination=PageMeta(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
            total_pages=total_pages,
        ),
    )


@eval_router.get(
    "/runs/{run_id}",
    response_model=ApiEnvelope[EvaluationRunDetailResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve evaluation run summary and immutable per-case results",
)
def get_evaluation_run(
    run_id: uuid.UUID,
    ctx: AuthContext = Depends(get_current_auth),
    service: EvaluationService = Depends(get_evaluation_service),
) -> ApiEnvelope[EvaluationRunDetailResponse]:
    run, results = service.get_run_detail(ctx, run_id=run_id)
    return ApiEnvelope(
        data=EvaluationRunDetailResponse(
            run=EvaluationRunResponse.model_validate(run),
            results=[EvaluationCaseResultResponse.model_validate(r) for r in results],
        )
    )


@eval_router.get(
    "/compare",
    response_model=ApiEnvelope[EvaluationRunCompareResponse],
    status_code=status.HTTP_200_OK,
    summary="Compare two evaluation runs across model/prompt versions and detect regressions",
)
def compare_evaluation_runs_endpoint(
    current_run_id: uuid.UUID = Query(...),
    baseline_run_id: uuid.UUID = Query(...),
    tolerance: float | None = Query(default=None, ge=0.0, le=1.0),
    ctx: AuthContext = Depends(get_current_auth),
    service: EvaluationService = Depends(get_evaluation_service),
) -> ApiEnvelope[EvaluationRunCompareResponse]:
    comparison = service.compare_runs(
        ctx,
        current_run_id=current_run_id,
        baseline_run_id=baseline_run_id,
        tolerance=tolerance,
    )
    return ApiEnvelope(data=EvaluationRunCompareResponse.model_validate(comparison))


@eval_router.get(
    "/regressions",
    response_model=PaginatedResponse[EvaluationRunResponse],
    status_code=status.HTTP_200_OK,
    summary="Inspect evaluation runs where quality gate regressions were detected",
)
def list_regressions(
    dimension: EvalDimension | None = Query(default=None),
    pagination: PaginationParams = Depends(get_pagination_params),
    ctx: AuthContext = Depends(get_current_auth),
    service: EvaluationService = Depends(get_evaluation_service),
) -> PaginatedResponse[EvaluationRunResponse]:
    rows, total = service.list_runs(
        ctx,
        dimension=dimension,
        regression_detected=True,
        offset=pagination.offset,
        limit=pagination.limit,
    )
    total_pages = (total + pagination.page_size - 1) // pagination.page_size if total else 0
    return PaginatedResponse(
        data=[EvaluationRunResponse.model_validate(r) for r in rows],
        pagination=PageMeta(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
            total_pages=total_pages,
        ),
    )


@obs_router.get(
    "/traces",
    response_model=PaginatedResponse[AiExecutionTraceResponse],
    status_code=status.HTTP_200_OK,
    summary="Inspect sanitized AI execution traces across RAG, tools, agents, and extraction",
)
def list_execution_traces(
    operation_type: TraceOperationType | None = Query(default=None),
    trace_status: TraceStatus | None = Query(default=None, alias="status"),
    workflow_run_id: uuid.UUID | None = Query(default=None),
    correlation_id: str | None = Query(default=None),
    model_name: str | None = Query(default=None),
    pagination: PaginationParams = Depends(get_pagination_params),
    ctx: AuthContext = Depends(get_current_auth),
    service: EvaluationService = Depends(get_evaluation_service),
) -> PaginatedResponse[AiExecutionTraceResponse]:
    rows, total = service.list_traces(
        ctx,
        operation_type=operation_type,
        status=trace_status,
        workflow_run_id=workflow_run_id,
        correlation_id=correlation_id,
        model_name=model_name,
        offset=pagination.offset,
        limit=pagination.limit,
    )
    total_pages = (total + pagination.page_size - 1) // pagination.page_size if total else 0
    return PaginatedResponse(
        data=[AiExecutionTraceResponse.model_validate(r) for r in rows],
        pagination=PageMeta(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
            total_pages=total_pages,
        ),
    )


@obs_router.get(
    "/metrics",
    response_model=ApiEnvelope[ObservabilityMetricsResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve aggregated AI token usage, inference cost, latency, and failure metrics",
)
def get_observability_metrics(
    operation_type: TraceOperationType | None = Query(default=None),
    ctx: AuthContext = Depends(get_current_auth),
    service: EvaluationService = Depends(get_evaluation_service),
) -> ApiEnvelope[ObservabilityMetricsResponse]:
    data = service.get_observability_metrics(ctx, operation_type=operation_type)
    return ApiEnvelope(data=ObservabilityMetricsResponse.model_validate(data))
