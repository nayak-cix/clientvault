"""Phase 4 LLM Evaluation & Observability application service."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.ai.eval_runners import (
    CaseEvaluationOutcome,
    EVALUATOR_VERSION,
    compare_evaluation_runs,
    evaluate_agent_case,
    evaluate_extraction_case,
    evaluate_rag_case,
    evaluate_tool_calling_case,
    get_builtin_benchmark_cases,
)
from app.ai.tools import ToolRegistry, build_default_tool_registry
from app.core.config import AppSettings
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.db.models.evaluation import (
    AiExecutionTrace,
    EvaluationCase,
    EvaluationCaseResult,
    EvaluationDataset,
    EvaluationRun,
)
from app.db.session import tenant_session
from app.observability.metrics import ObservabilityRegistry
from app.observability.tracing import compute_token_cost_usd, sanitize_trace_payload
from app.repositories.evaluation import EvaluationRepository
from app.security.audit import AuditService
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService
from app.services.rag_retrieval_service import RagRetrievalService

logger = logging.getLogger("clientvault.services.evaluation")

_READ_PERMS = ("audit:read", "reconciliation:read", "exceptions:read", "documents:read")
_WRITE_PERMS = (
    "users:manage",
    "reconciliation:run",
    "exceptions:investigate",
    "close:signoff",
)
_VALID_DIMENSIONS = ("extraction", "rag", "tool_calling", "agent")


class EvaluationService:
    """Governs versioned evaluation datasets, reproducible runs, regression gates, and trace queries."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        settings: AppSettings,
        observability: ObservabilityRegistry | None = None,
        rag_service: RagRetrievalService | None = None,
        tool_registry: ToolRegistry | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._observability = observability
        self._rag_service = rag_service
        self._tool_registry = tool_registry or build_default_tool_registry()

    def create_dataset(
        self,
        ctx: AuthContext,
        *,
        dataset_key: str,
        dimension: str,
        title: str,
        description: str | None = None,
        metadata_json: dict[str, Any] | None = None,
        cases: list[dict[str, Any]] | None = None,
    ) -> tuple[EvaluationDataset, list[EvaluationCase]]:
        AuthorizationService.authorize_any(ctx, required_permissions=_WRITE_PERMS)
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None
        if dimension not in _VALID_DIMENSIONS:
            raise ValidationError(f"Unsupported evaluation dimension '{dimension}'")

        cleaned_key = dataset_key.strip().lower()
        if not cleaned_key:
            raise ValidationError("dataset_key is required")

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = EvaluationRepository(ts)
            next_version = repo.get_latest_dataset_version(
                firm_id=firm_id, dataset_key=cleaned_key
            ) + 1
            ds = repo.create_dataset(
                EvaluationDataset(
                    firm_id=firm_id,
                    dataset_key=cleaned_key,
                    version=next_version,
                    dimension=dimension,
                    title=title.strip(),
                    description=description.strip() if description else None,
                    status="active",
                    metadata_json=dict(metadata_json or {}),
                    created_by_membership_id=ctx.active_membership_id,
                )
            )
            created_cases: list[EvaluationCase] = []
            seen_keys: set[str] = set()
            for idx, c in enumerate(cases or []):
                ckey = str(c.get("case_key") or f"case-{idx + 1}").strip()
                if ckey in seen_keys:
                    raise ConflictError(f"Duplicate case_key '{ckey}' in dataset payload")
                seen_keys.add(ckey)
                case_row = repo.create_case(
                    EvaluationCase(
                        firm_id=firm_id,
                        dataset_id=ds.id,
                        case_key=ckey,
                        dimension=dimension,
                        title=str(c.get("title") or ckey).strip()[:200],
                        input_payload=dict(c.get("input_payload") or {}),
                        expected_output=dict(c.get("expected_output") or {}),
                        grading_mode=str(c.get("grading_mode") or "deterministic"),
                        tags=list(c.get("tags") or []),
                    )
                )
                created_cases.append(case_row)

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="ai.evaluation_dataset.created",
                entity_type="ai_evaluation_dataset",
                entity_id=ds.id,
                new_state_ref={
                    "dataset_key": ds.dataset_key,
                    "version": ds.version,
                    "dimension": ds.dimension,
                    "case_count": len(created_cases),
                },
            )
            ts.flush()
            ts.refresh(ds)
            for row in created_cases:
                ts.refresh(row)
            return ds, created_cases

    def seed_builtin_dataset(
        self,
        ctx: AuthContext,
        *,
        dimension: str,
        dataset_key: str | None = None,
    ) -> tuple[EvaluationDataset, list[EvaluationCase]]:
        if dimension not in _VALID_DIMENSIONS:
            raise ValidationError(f"Unsupported evaluation dimension '{dimension}'")
        cases = get_builtin_benchmark_cases(dimension)
        return self.create_dataset(
            ctx,
            dataset_key=dataset_key or f"builtin-{dimension}-benchmark",
            dimension=dimension,
            title=f"Built-in {dimension.replace('_', ' ').title()} Benchmark",
            description="Deterministic baseline benchmark dataset seeded by ClientVault Phase 4.",
            metadata_json={"builtin": True, "evaluator_version": EVALUATOR_VERSION},
            cases=cases,
        )

    def add_case(
        self,
        ctx: AuthContext,
        *,
        dataset_id: uuid.UUID,
        case_key: str,
        title: str,
        input_payload: dict[str, Any],
        expected_output: dict[str, Any],
        grading_mode: str = "deterministic",
        tags: list[str] | None = None,
    ) -> EvaluationCase:
        AuthorizationService.authorize_any(ctx, required_permissions=_WRITE_PERMS)
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = EvaluationRepository(ts)
            ds = repo.get_dataset(firm_id=firm_id, dataset_id=dataset_id)
            if ds is None:
                raise NotFoundError("Evaluation dataset was not found")
            existing = repo.get_case_by_key(
                firm_id=firm_id, dataset_id=ds.id, case_key=case_key.strip()
            )
            if existing is not None:
                raise ConflictError(
                    f"Case '{case_key.strip()}' already exists in dataset version {ds.version}"
                )
            row = repo.create_case(
                EvaluationCase(
                    firm_id=firm_id,
                    dataset_id=ds.id,
                    case_key=case_key.strip(),
                    dimension=ds.dimension,
                    title=title.strip(),
                    input_payload=dict(input_payload or {}),
                    expected_output=dict(expected_output or {}),
                    grading_mode=grading_mode,
                    tags=list(tags or []),
                )
            )
            ts.flush()
            ts.refresh(row)
            return row

    def list_datasets(
        self,
        ctx: AuthContext,
        *,
        dimension: str | None = None,
        status: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[EvaluationDataset], int]:
        AuthorizationService.authorize_any(ctx, required_permissions=_READ_PERMS)
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            return EvaluationRepository(ts).list_datasets(
                firm_id=firm_id,
                dimension=dimension,
                status=status,
                offset=offset,
                limit=limit,
            )

    def get_dataset_with_cases(
        self, ctx: AuthContext, *, dataset_id: uuid.UUID
    ) -> tuple[EvaluationDataset, list[EvaluationCase]]:
        AuthorizationService.authorize_any(ctx, required_permissions=_READ_PERMS)
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            repo = EvaluationRepository(ts)
            ds = repo.get_dataset(firm_id=firm_id, dataset_id=dataset_id)
            if ds is None:
                raise NotFoundError("Evaluation dataset was not found")
            cases, _ = repo.list_cases(firm_id=firm_id, dataset_id=ds.id)
            return ds, cases

    def start_evaluation_run(
        self,
        ctx: AuthContext,
        *,
        dataset_id: uuid.UUID,
        provider_name: str = "deterministic_fallback",
        model_name: str = "deterministic",
        model_version: str = "v1",
        prompt_version: str = "p6-eval-v1",
        tool_version: str | None = None,
        methodology: str = "deterministic",
        baseline_run_id: uuid.UUID | None = None,
        regression_tolerance: float | None = None,
        min_pass_rate: float | None = None,
        max_hallucination_rate: float | None = None,
    ) -> tuple[EvaluationRun, list[EvaluationCaseResult]]:
        AuthorizationService.authorize_any(ctx, required_permissions=_WRITE_PERMS)
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        tol = (
            regression_tolerance
            if regression_tolerance is not None
            else self._settings.eval_default_regression_tolerance
        )
        min_pr = (
            min_pass_rate
            if min_pass_rate is not None
            else self._settings.eval_min_pass_rate
        )
        max_hall = (
            max_hallucination_rate
            if max_hallucination_rate is not None
            else self._settings.eval_max_hallucination_rate
        )

        with tenant_session(self._session_factory, firm_id) as ts:
            repo = EvaluationRepository(ts)
            ds = repo.get_dataset(firm_id=firm_id, dataset_id=dataset_id)
            if ds is None:
                raise NotFoundError("Evaluation dataset was not found")
            cases, _ = repo.list_cases(firm_id=firm_id, dataset_id=ds.id)
            if not cases:
                raise ValidationError("Cannot execute evaluation run on an empty dataset")

            baseline_summary: dict[str, Any] | None = None
            if baseline_run_id is not None:
                baseline_run = repo.get_run(firm_id=firm_id, run_id=baseline_run_id)
                if baseline_run is None:
                    raise NotFoundError("Baseline evaluation run was not found")
                if baseline_run.dimension != ds.dimension:
                    raise ValidationError(
                        "Baseline evaluation run dimension must match dataset dimension"
                    )
                baseline_summary = dict(baseline_run.summary_metrics or {})

            repro_cfg = {
                "dataset_key": ds.dataset_key,
                "dataset_version": ds.version,
                "dimension": ds.dimension,
                "provider_name": provider_name,
                "model_name": model_name,
                "model_version": model_version,
                "prompt_version": prompt_version,
                "tool_version": tool_version,
                "evaluator_version": EVALUATOR_VERSION,
                "methodology": methodology,
                "tolerance": tol,
                "min_pass_rate": min_pr,
                "max_hallucination_rate": max_hall,
            }
            run = repo.create_run(
                EvaluationRun(
                    firm_id=firm_id,
                    dataset_id=ds.id,
                    dataset_version=ds.version,
                    dimension=ds.dimension,
                    baseline_run_id=baseline_run_id,
                    provider_name=provider_name,
                    model_name=model_name,
                    model_version=model_version,
                    prompt_version=prompt_version,
                    tool_version=tool_version,
                    evaluator_version=EVALUATOR_VERSION,
                    methodology=methodology,
                    reproducible_config=repro_cfg,
                    status="running",
                    initiated_by_membership_id=ctx.active_membership_id,
                    started_at=datetime.now(timezone.utc),
                )
            )

            results: list[EvaluationCaseResult] = []
            passed_count = 0
            failed_count = 0
            total_tokens = 0
            total_cost = Decimal("0.000000")
            total_latency = 0
            metric_buckets: dict[str, list[float]] = {}
            scores: list[float] = []

            for case in cases:
                try:
                    outcome = self._evaluate_single_case(
                        ctx=ctx, dimension=ds.dimension, case=case
                    )
                except Exception as exc:
                    outcome = CaseEvaluationOutcome(
                        passed=False,
                        score=0.0,
                        metrics={"error": 1.0},
                        deterministic_checks={"execution_succeeded": False},
                        actual_summary={"error_type": type(exc).__name__},
                        failure_reason=f"Case execution error: {type(exc).__name__}",
                    )

                if outcome.passed:
                    passed_count += 1
                else:
                    failed_count += 1

                scores.append(outcome.score)
                total_tokens += max(0, outcome.tokens_used)
                case_cost = outcome.estimated_cost_usd
                if case_cost == Decimal("0") and outcome.tokens_used > 0:
                    case_cost = compute_token_cost_usd(
                        settings=self._settings,
                        model_name=model_name,
                        prompt_tokens=outcome.tokens_used // 2,
                        completion_tokens=outcome.tokens_used - (outcome.tokens_used // 2),
                    )
                total_cost += case_cost
                total_latency += max(0, outcome.latency_ms)

                for m_key, m_val in outcome.metrics.items():
                    if isinstance(m_val, (int, float)):
                        metric_buckets.setdefault(m_key, []).append(float(m_val))

                res_row = repo.create_case_result(
                    EvaluationCaseResult(
                        firm_id=firm_id,
                        evaluation_run_id=run.id,
                        case_id=case.id,
                        case_key=case.case_key,
                        dimension=ds.dimension,
                        passed=outcome.passed,
                        score=Decimal(f"{outcome.score:.4f}"),
                        metrics=outcome.metrics,
                        deterministic_checks=outcome.deterministic_checks,
                        model_grade=outcome.model_grade,
                        actual_summary=outcome.actual_summary,
                        failure_reason=outcome.failure_reason,
                        tokens_used=outcome.tokens_used,
                        estimated_cost_usd=case_cost,
                        latency_ms=outcome.latency_ms,
                    )
                )
                results.append(res_row)

            total_cases = len(results)
            pass_rate = round(passed_count / total_cases, 4) if total_cases else 0.0
            avg_score = round(sum(scores) / len(scores), 4) if scores else 0.0
            summary_metrics: dict[str, Any] = {
                "pass_rate": pass_rate,
                "avg_score": avg_score,
            }
            for m_key, vals in metric_buckets.items():
                summary_metrics[m_key] = round(sum(vals) / len(vals), 4)

            regression_detected, regression_summary = compare_evaluation_runs(
                current_summary=summary_metrics,
                baseline_summary=baseline_summary,
                tolerance=tol,
                min_pass_rate=min_pr,
                max_hallucination_rate=max_hall,
            )

            repo.update_run_completion(
                run=run,
                status="completed",
                total_cases=total_cases,
                passed_cases=passed_count,
                failed_cases=failed_count,
                summary_metrics=summary_metrics,
                regression_detected=regression_detected,
                regression_summary=regression_summary,
                total_tokens=total_tokens,
                estimated_cost_usd=total_cost.quantize(Decimal("0.000001")),
                total_latency_ms=total_latency,
                completed_at=datetime.now(timezone.utc),
            )

            if self._observability is not None:
                self._observability.record_trace(
                    firm_id=firm_id,
                    actor_membership_id=ctx.active_membership_id,
                    operation_type="evaluation",
                    provider_name=provider_name,
                    model_name=model_name,
                    model_version=model_version,
                    prompt_version=prompt_version,
                    tool_version=tool_version,
                    prompt_tokens=total_tokens,
                    completion_tokens=0,
                    estimated_cost_usd=total_cost,
                    latency_ms=total_latency,
                    status="succeeded",
                    metadata=sanitize_trace_payload(
                        {
                            "evaluation_run_id": str(run.id),
                            "dimension": ds.dimension,
                            "dataset_key": ds.dataset_key,
                            "dataset_version": ds.version,
                            "pass_rate": pass_rate,
                            "regression_detected": regression_detected,
                        }
                    ),
                    session=ts,
                )

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="ai.evaluation_run.completed",
                entity_type="ai_evaluation_run",
                entity_id=run.id,
                new_state_ref={
                    "dimension": ds.dimension,
                    "dataset_version": ds.version,
                    "total_cases": total_cases,
                    "passed_cases": passed_count,
                    "regression_detected": regression_detected,
                },
            )
            ts.flush()
            ts.refresh(run)
            for res_row in results:
                ts.refresh(res_row)
            return run, results

    def _evaluate_single_case(
        self, *, ctx: AuthContext, dimension: str, case: EvaluationCase
    ) -> CaseEvaluationOutcome:
        payload = dict(case.input_payload or {})
        expected = dict(case.expected_output or {})

        if dimension == "extraction":
            return evaluate_extraction_case(
                input_payload=payload,
                expected_output=expected,
                settings=self._settings,
            )
        if dimension == "rag":
            live_data: dict[str, Any] | None = None
            if payload.get("run_live_retrieval") and self._rag_service is not None:
                ans = self._rag_service.answer_query(
                    ctx,
                    query=str(payload.get("query") or ""),
                    top_k=int(payload.get("k") or 5),
                    client_id=(
                        uuid.UUID(str(payload["client_id"]))
                        if payload.get("client_id")
                        else None
                    ),
                    source_types=payload.get("source_types"),
                )
                live_data = {
                    "k": int(payload.get("k") or 5),
                    "retrieved_source_ids": [
                        str(c.source_id) for c in ans.retrieved_evidence_citations
                    ],
                    "cited_source_ids": [
                        str(c.source_id) for c in ans.retrieved_evidence_citations
                    ],
                    "insufficient_evidence": ans.insufficient_evidence,
                    "answer_text": ans.answer,
                    "evidence_texts": [
                        c.excerpt for c in ans.retrieved_evidence_citations
                    ],
                }
            return evaluate_rag_case(
                input_payload={**payload, "case_key": case.case_key},
                expected_output=expected,
                live_retrieval=live_data,
            )
        if dimension == "tool_calling":
            return evaluate_tool_calling_case(
                input_payload=payload,
                expected_output=expected,
                registry=self._tool_registry,
            )
        if dimension == "agent":
            return evaluate_agent_case(
                input_payload=payload,
                expected_output=expected,
            )
        raise ValidationError(f"Unsupported evaluation dimension '{dimension}'")

    def list_runs(
        self,
        ctx: AuthContext,
        *,
        dimension: str | None = None,
        dataset_id: uuid.UUID | None = None,
        regression_detected: bool | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[EvaluationRun], int]:
        AuthorizationService.authorize_any(ctx, required_permissions=_READ_PERMS)
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            return EvaluationRepository(ts).list_runs(
                firm_id=firm_id,
                dimension=dimension,
                dataset_id=dataset_id,
                regression_detected=regression_detected,
                offset=offset,
                limit=limit,
            )

    def get_run_detail(
        self, ctx: AuthContext, *, run_id: uuid.UUID
    ) -> tuple[EvaluationRun, list[EvaluationCaseResult]]:
        AuthorizationService.authorize_any(ctx, required_permissions=_READ_PERMS)
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            repo = EvaluationRepository(ts)
            run = repo.get_run(firm_id=firm_id, run_id=run_id)
            if run is None:
                raise NotFoundError("Evaluation run was not found")
            results = repo.list_case_results(firm_id=firm_id, run_id=run.id)
            return run, results

    def compare_runs(
        self,
        ctx: AuthContext,
        *,
        current_run_id: uuid.UUID,
        baseline_run_id: uuid.UUID,
        tolerance: float | None = None,
    ) -> dict[str, Any]:
        AuthorizationService.authorize_any(ctx, required_permissions=_READ_PERMS)
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            repo = EvaluationRepository(ts)
            cur = repo.get_run(firm_id=firm_id, run_id=current_run_id)
            base = repo.get_run(firm_id=firm_id, run_id=baseline_run_id)
            if cur is None or base is None:
                raise NotFoundError("Evaluation run was not found for comparison")
            if cur.dimension != base.dimension:
                raise ValidationError(
                    "Cannot compare evaluation runs from different dimensions"
                )
            reg_detected, comparison = compare_evaluation_runs(
                current_summary=dict(cur.summary_metrics or {}),
                baseline_summary=dict(base.summary_metrics or {}),
                tolerance=(
                    tolerance
                    if tolerance is not None
                    else self._settings.eval_default_regression_tolerance
                ),
                min_pass_rate=self._settings.eval_min_pass_rate,
                max_hallucination_rate=self._settings.eval_max_hallucination_rate,
            )
            return {
                "current_run_id": cur.id,
                "baseline_run_id": base.id,
                "dimension": cur.dimension,
                "current_model": f"{cur.provider_name}/{cur.model_name}@{cur.prompt_version}",
                "baseline_model": f"{base.provider_name}/{base.model_name}@{base.prompt_version}",
                "regression_detected": reg_detected,
                **comparison,
            }

    def list_traces(
        self,
        ctx: AuthContext,
        *,
        operation_type: str | None = None,
        status: str | None = None,
        workflow_run_id: uuid.UUID | None = None,
        correlation_id: str | None = None,
        model_name: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[AiExecutionTrace], int]:
        AuthorizationService.authorize_any(ctx, required_permissions=_READ_PERMS)
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            return EvaluationRepository(ts).list_traces(
                firm_id=firm_id,
                operation_type=operation_type,
                status=status,
                workflow_run_id=workflow_run_id,
                correlation_id=correlation_id,
                model_name=model_name,
                offset=offset,
                limit=limit,
            )

    def get_observability_metrics(
        self, ctx: AuthContext, *, operation_type: str | None = None
    ) -> dict[str, Any]:
        AuthorizationService.authorize_any(ctx, required_permissions=_READ_PERMS)
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            db_metrics = EvaluationRepository(ts).get_observability_metrics(
                firm_id=firm_id, operation_type=operation_type
            )
        if self._observability is not None:
            db_metrics["in_process_counters"] = self._observability.snapshot()
        return db_metrics
