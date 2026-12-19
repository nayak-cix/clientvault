"""Deterministic retrieval evaluation metrics (Recall@K, Precision@K, MRR, NDCG@K)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class RetrievalCaseMetrics:
    case_id: str
    recall_at_k: float
    precision_at_k: float
    reciprocal_rank: float
    ndcg_at_k: float
    k: int


@dataclass(frozen=True)
class RetrievalSuiteReport:
    case_count: int
    k: int
    mean_recall_at_k: float
    mean_precision_at_k: float
    mean_reciprocal_rank: float
    mean_ndcg_at_k: float
    cases: list[RetrievalCaseMetrics]


def compute_retrieval_metrics(
    *,
    case_id: str,
    retrieved_ids: Sequence[str],
    relevant_ids: set[str],
    k: int,
) -> RetrievalCaseMetrics:
    """Compute standard IR metrics over ranked retrieved source/document IDs."""
    top_k = list(retrieved_ids[:k])
    if not relevant_ids:
        return RetrievalCaseMetrics(
            case_id=case_id,
            recall_at_k=1.0 if not top_k else 0.0,
            precision_at_k=0.0,
            reciprocal_rank=0.0,
            ndcg_at_k=1.0 if not top_k else 0.0,
            k=k,
        )

    hits = [1 if item in relevant_ids else 0 for item in top_k]
    unique_hits = len(set(top_k) & relevant_ids)
    recall = unique_hits / len(relevant_ids)
    precision = sum(hits) / max(1, len(top_k))

    rr = 0.0
    for idx, hit in enumerate(hits, start=1):
        if hit:
            rr = 1.0 / idx
            break

    dcg = sum(hit / math.log2(idx + 1) for idx, hit in enumerate(hits, start=1))
    ideal_len = min(len(relevant_ids), k)
    idcg = sum(1.0 / math.log2(idx + 1) for idx in range(1, ideal_len + 1))
    ndcg = (dcg / idcg) if idcg > 0 else 0.0

    return RetrievalCaseMetrics(
        case_id=case_id,
        recall_at_k=round(recall, 4),
        precision_at_k=round(precision, 4),
        reciprocal_rank=round(rr, 4),
        ndcg_at_k=round(ndcg, 4),
        k=k,
    )


def aggregate_retrieval_metrics(
    cases: list[RetrievalCaseMetrics], *, k: int
) -> RetrievalSuiteReport:
    if not cases:
        return RetrievalSuiteReport(
            case_count=0,
            k=k,
            mean_recall_at_k=0.0,
            mean_precision_at_k=0.0,
            mean_reciprocal_rank=0.0,
            mean_ndcg_at_k=0.0,
            cases=[],
        )
    n = len(cases)
    return RetrievalSuiteReport(
        case_count=n,
        k=k,
        mean_recall_at_k=round(sum(c.recall_at_k for c in cases) / n, 4),
        mean_precision_at_k=round(sum(c.precision_at_k for c in cases) / n, 4),
        mean_reciprocal_rank=round(sum(c.reciprocal_rank for c in cases) / n, 4),
        mean_ndcg_at_k=round(sum(c.ndcg_at_k for c in cases) / n, 4),
        cases=cases,
    )
