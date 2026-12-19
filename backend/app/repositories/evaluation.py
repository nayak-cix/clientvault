"""Phase 4 persistence repository for execution traces, datasets, cases, runs, and results."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models.evaluation import (
    AiExecutionTrace,
    EvaluationCase,
    EvaluationCaseResult,
    EvaluationDataset,
    EvaluationRun,
)


class EvaluationRepository:
    """Tenant-scoped data access for LLM evaluation and execution traces."""

    def __init__(self, session: Session) -> None:
        self._session = session

    # --- Traces & Observability ---

    def list_traces(
        self,
        *,
        firm_id: uuid.UUID,
        offset: int = 0,
        limit: int = 50,
        operation_type: str | None = None,
        status: str | None = None,
        workflow_run_id: uuid.UUID | None = None,
        correlation_id: str | None = None,
        model_name: str | None = None,
    ) -> tuple[list[AiExecutionTrace], int]:
        stmt = select(AiExecutionTrace).where(AiExecutionTrace.firm_id == firm_id)
        count_stmt = select(func.count(AiExecutionTrace.id)).where(
            AiExecutionTrace.firm_id == firm_id
        )
        if operation_type:
            stmt = stmt.where(AiExecutionTrace.operation_type == operation_type)
            count_stmt = count_stmt.where(AiExecutionTrace.operation_type == operation_type)
        if status:
            stmt = stmt.where(AiExecutionTrace.status == status)
            count_stmt = count_stmt.where(AiExecutionTrace.status == status)
        if workflow_run_id:
            stmt = stmt.where(AiExecutionTrace.workflow_run_id == workflow_run_id)
            count_stmt = count_stmt.where(AiExecutionTrace.workflow_run_id == workflow_run_id)
        if correlation_id:
            stmt = stmt.where(AiExecutionTrace.correlation_id == correlation_id)
            count_stmt = count_stmt.where(AiExecutionTrace.correlation_id == correlation_id)
        if model_name:
            stmt = stmt.where(AiExecutionTrace.model_name == model_name)
            count_stmt = count_stmt.where(AiExecutionTrace.model_name == model_name)

        total = int(self._session.execute(count_stmt).scalar_one())
        rows = list(
            self._session.execute(
                stmt.order_by(AiExecutionTrace.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
            .scalars()
            .all()
        )
        return rows, total

    def get_trace(
        self, *, firm_id: uuid.UUID, trace_id: uuid.UUID
    ) -> AiExecutionTrace | None:
        return self._session.execute(
            select(AiExecutionTrace).where(
                AiExecutionTrace.firm_id == firm_id, AiExecutionTrace.id == trace_id
            )
        ).scalar_one_or_none()

    def get_observability_metrics(
        self, *, firm_id: uuid.UUID, operation_type: str | None = None
    ) -> dict[str, Any]:
        where_clauses = [AiExecutionTrace.firm_id == firm_id]
        if operation_type:
            where_clauses.append(AiExecutionTrace.operation_type == operation_type)

        agg_row = self._session.execute(
            select(
                func.count(AiExecutionTrace.id),
                func.coalesce(func.sum(AiExecutionTrace.prompt_tokens), 0),
                func.coalesce(func.sum(AiExecutionTrace.completion_tokens), 0),
                func.coalesce(func.sum(AiExecutionTrace.total_tokens), 0),
                func.coalesce(func.sum(AiExecutionTrace.estimated_cost_usd), 0),
                func.coalesce(func.avg(AiExecutionTrace.latency_ms), 0),
                func.coalesce(func.sum(AiExecutionTrace.retry_count), 0),
            ).where(*where_clauses)
        ).one()

        total_traces = int(agg_row[0] or 0)
        failed_traces = int(
            self._session.execute(
                select(func.count(AiExecutionTrace.id)).where(
                    *where_clauses,
                    AiExecutionTrace.status.in_(("failed", "timed_out", "rejected")),
                )
            ).scalar_one()
            or 0
        )

        by_op_rows = self._session.execute(
            select(
                AiExecutionTrace.operation_type,
                func.count(AiExecutionTrace.id),
                func.coalesce(func.sum(AiExecutionTrace.total_tokens), 0),
                func.coalesce(func.sum(AiExecutionTrace.estimated_cost_usd), 0),
                func.coalesce(func.avg(AiExecutionTrace.latency_ms), 0),
            )
            .where(*where_clauses)
            .group_by(AiExecutionTrace.operation_type)
        ).all()

        by_model_rows = self._session.execute(
            select(
                AiExecutionTrace.provider_name,
                AiExecutionTrace.model_name,
                func.count(AiExecutionTrace.id),
                func.coalesce(func.sum(AiExecutionTrace.total_tokens), 0),
                func.coalesce(func.sum(AiExecutionTrace.estimated_cost_usd), 0),
            )
            .where(*where_clauses)
            .group_by(AiExecutionTrace.provider_name, AiExecutionTrace.model_name)
        ).all()

        return {
            "total_traces": total_traces,
            "failed_traces": failed_traces,
            "failure_rate": round(failed_traces / total_traces, 4) if total_traces else 0.0,
            "prompt_tokens": int(agg_row[1] or 0),
            "completion_tokens": int(agg_row[2] or 0),
            "total_tokens": int(agg_row[3] or 0),
            "estimated_cost_usd": Decimal(str(agg_row[4] or 0)).quantize(Decimal("0.000001")),
            "avg_latency_ms": round(float(agg_row[5] or 0.0), 2),
            "total_retries": int(agg_row[6] or 0),
            "by_operation": [
                {
                    "operation_type": r[0],
                    "count": int(r[1]),
                    "total_tokens": int(r[2]),
                    "estimated_cost_usd": float(Decimal(str(r[3]))),
                    "avg_latency_ms": round(float(r[4] or 0.0), 2),
                }
                for r in by_op_rows
            ],
            "by_model": [
                {
                    "provider_name": r[0],
                    "model_name": r[1],
                    "count": int(r[2]),
                    "total_tokens": int(r[3]),
                    "estimated_cost_usd": float(Decimal(str(r[4]))),
                }
                for r in by_model_rows
            ],
        }

    # --- Evaluation Datasets & Cases ---

    def get_latest_dataset_version(
        self, *, firm_id: uuid.UUID, dataset_key: str
    ) -> int:
        val = self._session.execute(
            select(func.coalesce(func.max(EvaluationDataset.version), 0)).where(
                EvaluationDataset.firm_id == firm_id,
                EvaluationDataset.dataset_key == dataset_key,
            )
        ).scalar_one()
        return int(val or 0)

    def create_dataset(self, dataset: EvaluationDataset) -> EvaluationDataset:
        self._session.add(dataset)
        self._session.flush()
        return dataset

    def get_dataset(
        self, *, firm_id: uuid.UUID, dataset_id: uuid.UUID
    ) -> EvaluationDataset | None:
        return self._session.execute(
            select(EvaluationDataset).where(
                EvaluationDataset.firm_id == firm_id,
                EvaluationDataset.id == dataset_id,
            )
        ).scalar_one_or_none()

    def get_dataset_by_key_version(
        self, *, firm_id: uuid.UUID, dataset_key: str, version: int
    ) -> EvaluationDataset | None:
        return self._session.execute(
            select(EvaluationDataset).where(
                EvaluationDataset.firm_id == firm_id,
                EvaluationDataset.dataset_key == dataset_key,
                EvaluationDataset.version == version,
            )
        ).scalar_one_or_none()

    def list_datasets(
        self,
        *,
        firm_id: uuid.UUID,
        dimension: str | None = None,
        status: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[EvaluationDataset], int]:
        stmt = select(EvaluationDataset).where(EvaluationDataset.firm_id == firm_id)
        count_stmt = select(func.count(EvaluationDataset.id)).where(
            EvaluationDataset.firm_id == firm_id
        )
        if dimension:
            stmt = stmt.where(EvaluationDataset.dimension == dimension)
            count_stmt = count_stmt.where(EvaluationDataset.dimension == dimension)
        if status:
            stmt = stmt.where(EvaluationDataset.status == status)
            count_stmt = count_stmt.where(EvaluationDataset.status == status)
        total = int(self._session.execute(count_stmt).scalar_one())
        rows = list(
            self._session.execute(
                stmt.order_by(
                    EvaluationDataset.dataset_key.asc(),
                    EvaluationDataset.version.desc(),
                )
                .offset(offset)
                .limit(limit)
            )
            .scalars()
            .all()
        )
        return rows, total

    def create_case(self, case: EvaluationCase) -> EvaluationCase:
        self._session.add(case)
        self._session.flush()
        return case

    def get_case_by_key(
        self, *, firm_id: uuid.UUID, dataset_id: uuid.UUID, case_key: str
    ) -> EvaluationCase | None:
        return self._session.execute(
            select(EvaluationCase).where(
                EvaluationCase.firm_id == firm_id,
                EvaluationCase.dataset_id == dataset_id,
                EvaluationCase.case_key == case_key,
            )
        ).scalar_one_or_none()

    def list_cases(
        self,
        *,
        firm_id: uuid.UUID,
        dataset_id: uuid.UUID,
        offset: int = 0,
        limit: int = 200,
    ) -> tuple[list[EvaluationCase], int]:
        stmt = select(EvaluationCase).where(
            EvaluationCase.firm_id == firm_id,
            EvaluationCase.dataset_id == dataset_id,
        )
        count_stmt = select(func.count(EvaluationCase.id)).where(
            EvaluationCase.firm_id == firm_id,
            EvaluationCase.dataset_id == dataset_id,
        )
        total = int(self._session.execute(count_stmt).scalar_one())
        rows = list(
            self._session.execute(
                stmt.order_by(EvaluationCase.created_at.asc(), EvaluationCase.case_key.asc())
                .offset(offset)
                .limit(limit)
            )
            .scalars()
            .all()
        )
        return rows, total

    # --- Evaluation Runs & Case Results ---

    def create_run(self, run: EvaluationRun) -> EvaluationRun:
        self._session.add(run)
        self._session.flush()
        return run

    def get_run(
        self, *, firm_id: uuid.UUID, run_id: uuid.UUID
    ) -> EvaluationRun | None:
        return self._session.execute(
            select(EvaluationRun).where(
                EvaluationRun.firm_id == firm_id,
                EvaluationRun.id == run_id,
            )
        ).scalar_one_or_none()

    def list_runs(
        self,
        *,
        firm_id: uuid.UUID,
        dimension: str | None = None,
        dataset_id: uuid.UUID | None = None,
        regression_detected: bool | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[EvaluationRun], int]:
        stmt = select(EvaluationRun).where(EvaluationRun.firm_id == firm_id)
        count_stmt = select(func.count(EvaluationRun.id)).where(
            EvaluationRun.firm_id == firm_id
        )
        if dimension:
            stmt = stmt.where(EvaluationRun.dimension == dimension)
            count_stmt = count_stmt.where(EvaluationRun.dimension == dimension)
        if dataset_id:
            stmt = stmt.where(EvaluationRun.dataset_id == dataset_id)
            count_stmt = count_stmt.where(EvaluationRun.dataset_id == dataset_id)
        if regression_detected is not None:
            stmt = stmt.where(EvaluationRun.regression_detected == regression_detected)
            count_stmt = count_stmt.where(
                EvaluationRun.regression_detected == regression_detected
            )
        total = int(self._session.execute(count_stmt).scalar_one())
        rows = list(
            self._session.execute(
                stmt.order_by(EvaluationRun.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
            .scalars()
            .all()
        )
        return rows, total

    def update_run_completion(
        self,
        *,
        run: EvaluationRun,
        status: str,
        total_cases: int,
        passed_cases: int,
        failed_cases: int,
        summary_metrics: dict[str, Any],
        regression_detected: bool,
        regression_summary: dict[str, Any],
        total_tokens: int,
        estimated_cost_usd: Decimal,
        total_latency_ms: int,
        completed_at: datetime,
    ) -> EvaluationRun:
        run.status = status
        run.total_cases = total_cases
        run.passed_cases = passed_cases
        run.failed_cases = failed_cases
        run.summary_metrics = summary_metrics
        run.regression_detected = regression_detected
        run.regression_summary = regression_summary
        run.total_tokens = total_tokens
        run.estimated_cost_usd = estimated_cost_usd
        run.total_latency_ms = total_latency_ms
        run.completed_at = completed_at
        self._session.flush()
        return run

    def create_case_result(self, result: EvaluationCaseResult) -> EvaluationCaseResult:
        self._session.add(result)
        self._session.flush()
        return result

    def list_case_results(
        self, *, firm_id: uuid.UUID, run_id: uuid.UUID
    ) -> list[EvaluationCaseResult]:
        return list(
            self._session.execute(
                select(EvaluationCaseResult)
                .where(
                    EvaluationCaseResult.firm_id == firm_id,
                    EvaluationCaseResult.evaluation_run_id == run_id,
                )
                .order_by(EvaluationCaseResult.case_key.asc())
            )
            .scalars()
            .all()
        )
