"""Versioned /api/v1/ai/rag endpoints for Hybrid RAG indexing, ABAC, retrieval, and evaluation."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status

from app.ai.rag_eval import aggregate_retrieval_metrics, compute_retrieval_metrics
from app.api.dependencies import (
    get_rag_ingestion_service,
    get_rag_retrieval_service,
    require_any_permission,
    require_permission,
)
from app.core.exceptions import NotFoundError
from app.schemas.common import ApiEnvelope
from app.schemas.rag import (
    AccountingPolicyCreateRequest,
    AccountingPolicyResponse,
    ClientAccessGrantRequest,
    ClientAccessGrantResponse,
    RagAnswerRequest,
    RagAnswerResponse,
    RagCitationResponse,
    RagDeleteSourceResponse,
    RagDocumentAccessResponse,
    RagDocumentAccessUpdateRequest,
    RagIndexSyncRequest,
    RagIndexSyncResponse,
    RagRetrievalEvalCaseResult,
    RagRetrievalEvalRequest,
    RagRetrievalEvalResponse,
    RagRetrieveRequest,
    RagRetrieveResponse,
    RagSourceType,
)
from app.services.auth_service import AuthContext
from app.services.rag_ingestion_service import RagIngestionService
from app.services.rag_retrieval_service import RagRetrievalService

router = APIRouter(prefix="/ai/rag", tags=["AI Hybrid RAG"])


@router.post(
    "/policies",
    response_model=ApiEnvelope[AccountingPolicyResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create and index a tenant-scoped accounting policy",
)
def create_accounting_policy(
    payload: AccountingPolicyCreateRequest,
    ctx: AuthContext = Depends(
        require_any_permission("users:manage", "close:signoff", "retention:manage")
    ),
    service: RagIngestionService = Depends(get_rag_ingestion_service),
) -> ApiEnvelope[AccountingPolicyResponse]:
    row = service.create_accounting_policy(
        ctx,
        client_id=payload.client_id,
        policy_code=payload.policy_code,
        title=payload.title,
        category=payload.category,
        content_text=payload.content_text,
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
        version=payload.version,
        status=payload.status,
        sensitivity_level=payload.sensitivity_level,
        allowed_roles=payload.allowed_roles,
    )
    return ApiEnvelope(data=AccountingPolicyResponse.model_validate(row))


@router.get(
    "/policies",
    response_model=ApiEnvelope[list[AccountingPolicyResponse]],
    status_code=status.HTTP_200_OK,
    summary="List tenant-scoped accounting policies",
)
def list_accounting_policies(
    client_id: uuid.UUID | None = Query(default=None),
    policy_status: str | None = Query(default=None, alias="status"),
    ctx: AuthContext = Depends(require_any_permission("reconciliation:read", "documents:read")),
    service: RagIngestionService = Depends(get_rag_ingestion_service),
) -> ApiEnvelope[list[AccountingPolicyResponse]]:
    rows = service.list_accounting_policies(
        ctx, client_id=client_id, status=policy_status
    )
    return ApiEnvelope(data=[AccountingPolicyResponse.model_validate(r) for r in rows])


@router.put(
    "/grants",
    response_model=ApiEnvelope[ClientAccessGrantResponse],
    status_code=status.HTTP_200_OK,
    summary="Grant or update ABAC client-level access for a firm membership",
)
def upsert_client_access_grant(
    payload: ClientAccessGrantRequest,
    ctx: AuthContext = Depends(require_permission("users:manage")),
    service: RagIngestionService = Depends(get_rag_ingestion_service),
) -> ApiEnvelope[ClientAccessGrantResponse]:
    row = service.upsert_client_access_grant(
        ctx,
        membership_id=payload.membership_id,
        client_id=payload.client_id,
        access_level=payload.access_level,
    )
    return ApiEnvelope(data=ClientAccessGrantResponse.model_validate(row))


@router.get(
    "/grants",
    response_model=ApiEnvelope[list[ClientAccessGrantResponse]],
    status_code=status.HTTP_200_OK,
    summary="List ABAC client-level access grants within the active firm",
)
def list_client_access_grants(
    membership_id: uuid.UUID | None = Query(default=None),
    client_id: uuid.UUID | None = Query(default=None),
    ctx: AuthContext = Depends(require_permission("users:manage")),
    service: RagIngestionService = Depends(get_rag_ingestion_service),
) -> ApiEnvelope[list[ClientAccessGrantResponse]]:
    rows = service.list_client_access_grants(
        ctx, membership_id=membership_id, client_id=client_id
    )
    return ApiEnvelope(data=[ClientAccessGrantResponse.model_validate(r) for r in rows])


@router.delete(
    "/grants/{membership_id}/{client_id}",
    response_model=ApiEnvelope[dict[str, bool]],
    status_code=status.HTTP_200_OK,
    summary="Revoke an ABAC client-level access grant",
)
def revoke_client_access_grant(
    membership_id: uuid.UUID,
    client_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("users:manage")),
    service: RagIngestionService = Depends(get_rag_ingestion_service),
) -> ApiEnvelope[dict[str, bool]]:
    revoked = service.revoke_client_access_grant(
        ctx, membership_id=membership_id, client_id=client_id
    )
    if not revoked:
        raise NotFoundError("Client access grant was not found")
    return ApiEnvelope(data={"revoked": True})


@router.put(
    "/documents/{source_type}/{source_id}/access",
    response_model=ApiEnvelope[RagDocumentAccessResponse],
    status_code=status.HTTP_200_OK,
    summary="Set document-level ABAC sensitivity, allowed roles, and allowed memberships",
)
def update_document_access_policy(
    source_type: RagSourceType,
    source_id: uuid.UUID,
    payload: RagDocumentAccessUpdateRequest,
    ctx: AuthContext = Depends(require_permission("users:manage")),
    service: RagIngestionService = Depends(get_rag_ingestion_service),
) -> ApiEnvelope[RagDocumentAccessResponse]:
    doc = service.update_document_access_policy(
        ctx,
        source_type=source_type,
        source_id=source_id,
        sensitivity_level=payload.sensitivity_level,
        allowed_roles=payload.allowed_roles,
        allowed_membership_ids=payload.allowed_membership_ids,
    )
    return ApiEnvelope(data=RagDocumentAccessResponse.model_validate(doc))


@router.post(
    "/index/sync",
    response_model=ApiEnvelope[RagIndexSyncResponse],
    status_code=status.HTTP_200_OK,
    summary="Synchronize tenant financial sources into the Hybrid RAG index",
)
def sync_rag_index(
    payload: RagIndexSyncRequest | None = None,
    ctx: AuthContext = Depends(
        require_any_permission(
            "documents:upload",
            "reconciliation:run",
            "exceptions:investigate",
            "users:manage",
        )
    ),
    service: RagIngestionService = Depends(get_rag_ingestion_service),
) -> ApiEnvelope[RagIndexSyncResponse]:
    body = payload or RagIndexSyncRequest()
    res = service.sync_firm_sources(
        ctx,
        source_types=list(body.source_types) if body.source_types else None,
        client_id=body.client_id,
        force=body.force,
    )
    return ApiEnvelope(
        data=RagIndexSyncResponse(
            indexed_count=res.indexed_count,
            skipped_unchanged_count=res.skipped_unchanged_count,
            deleted_count=res.deleted_count,
            chunk_count=res.chunk_count,
            source_types_synced=res.source_types_synced,
        )
    )


@router.delete(
    "/sources/{source_type}/{source_id}",
    response_model=ApiEnvelope[RagDeleteSourceResponse],
    status_code=status.HTTP_200_OK,
    summary="Remove a deleted or obsolete source from the Hybrid RAG index",
)
def delete_rag_source(
    source_type: RagSourceType,
    source_id: uuid.UUID,
    ctx: AuthContext = Depends(
        require_any_permission("documents:upload", "users:manage", "retention:manage")
    ),
    service: RagIngestionService = Depends(get_rag_ingestion_service),
) -> ApiEnvelope[RagDeleteSourceResponse]:
    deleted = service.delete_source_from_index(
        ctx, source_type=source_type, source_id=source_id
    )
    if not deleted:
        raise NotFoundError("Indexed RAG source was not found")
    return ApiEnvelope(
        data=RagDeleteSourceResponse(
            source_type=source_type, source_id=source_id, deleted=True
        )
    )


@router.post(
    "/retrieve",
    response_model=ApiEnvelope[RagRetrieveResponse],
    status_code=status.HTTP_200_OK,
    summary="Execute permission-aware Hybrid RAG (BM25 + dense + RRF) retrieval",
)
def retrieve_rag_context(
    payload: RagRetrieveRequest,
    ctx: AuthContext = Depends(
        require_any_permission(
            "documents:read",
            "reconciliation:read",
            "exceptions:read",
            "audit:read",
        )
    ),
    service: RagRetrievalService = Depends(get_rag_retrieval_service),
) -> ApiEnvelope[RagRetrieveResponse]:
    res = service.retrieve(
        ctx,
        query=payload.query,
        top_k=payload.top_k,
        client_id=payload.client_id,
        period_id=payload.period_id,
        source_types=list(payload.source_types) if payload.source_types else None,
        min_confidence=payload.min_confidence,
        max_sensitivity=payload.max_sensitivity,
    )
    return ApiEnvelope(
        data=RagRetrieveResponse(
            query_hash=res.query_hash,
            top_k=res.top_k,
            min_confidence=res.min_confidence,
            confidence_passed=res.confidence_passed,
            top_score=res.top_score,
            citations=[RagCitationResponse(**c.__dict__) for c in res.citations],
            assembled_context=res.assembled_context,
            injection_signals=res.injection_signals,
            latency_ms=res.latency_ms,
        )
    )


@router.post(
    "/answer",
    response_model=ApiEnvelope[RagAnswerResponse],
    status_code=status.HTTP_200_OK,
    summary="Answer a financial query strictly from authorized retrieved citations",
)
def answer_rag_query(
    payload: RagAnswerRequest,
    ctx: AuthContext = Depends(
        require_any_permission(
            "documents:read",
            "reconciliation:read",
            "exceptions:read",
            "audit:read",
        )
    ),
    service: RagRetrievalService = Depends(get_rag_retrieval_service),
) -> ApiEnvelope[RagAnswerResponse]:
    ans = service.answer_query(
        ctx,
        query=payload.query,
        top_k=payload.top_k,
        client_id=payload.client_id,
        period_id=payload.period_id,
        source_types=list(payload.source_types) if payload.source_types else None,
        min_confidence=payload.min_confidence,
    )
    return ApiEnvelope(
        data=RagAnswerResponse(
            insufficient_evidence=ans.insufficient_evidence,
            answer=ans.answer,
            verified_facts=ans.verified_facts,
            retrieved_evidence_citations=[
                RagCitationResponse(**c.__dict__)
                for c in ans.retrieved_evidence_citations
            ],
            model_hypotheses=ans.model_hypotheses,
            provider_name=ans.provider_name,
            model_name=ans.model_name,
            confidence_passed=ans.confidence_passed,
            top_score=ans.top_score,
            injection_signals=ans.injection_signals,
        )
    )


@router.post(
    "/evaluate",
    response_model=ApiEnvelope[RagRetrievalEvalResponse],
    status_code=status.HTTP_200_OK,
    summary="Evaluate Hybrid RAG retrieval quality (Recall@K, Precision@K, MRR, NDCG@K)",
)
def evaluate_rag_retrieval(
    payload: RagRetrievalEvalRequest,
    ctx: AuthContext = Depends(
        require_any_permission("reconciliation:read", "documents:read", "audit:read")
    ),
    service: RagRetrievalService = Depends(get_rag_retrieval_service),
) -> ApiEnvelope[RagRetrievalEvalResponse]:
    case_metrics = []
    for case in payload.cases:
        res = service.retrieve(
            ctx,
            query=case.query,
            top_k=payload.k,
            client_id=case.client_id,
            source_types=list(case.source_types) if case.source_types else None,
            min_confidence=case.min_confidence,
            log_event=False,
        )
        retrieved_ids = [str(c.source_id) for c in res.citations]
        relevant_ids = {str(sid) for sid in case.relevant_source_ids}
        case_metrics.append(
            compute_retrieval_metrics(
                case_id=case.case_id,
                retrieved_ids=retrieved_ids,
                relevant_ids=relevant_ids,
                k=payload.k,
            )
        )
    suite = aggregate_retrieval_metrics(case_metrics, k=payload.k)
    return ApiEnvelope(
        data=RagRetrievalEvalResponse(
            case_count=suite.case_count,
            k=suite.k,
            mean_recall_at_k=suite.mean_recall_at_k,
            mean_precision_at_k=suite.mean_precision_at_k,
            mean_reciprocal_rank=suite.mean_reciprocal_rank,
            mean_ndcg_at_k=suite.mean_ndcg_at_k,
            cases=[RagRetrievalEvalCaseResult(**c.__dict__) for c in suite.cases],
        )
    )
