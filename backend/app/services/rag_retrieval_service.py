"""Permission-aware Hybrid RAG retrieval (BM25 + dense + RRF), context builder, and anti-fabrication Q&A."""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.embeddings import EmbeddingProvider
from app.ai.models_adapter import ModelProvider
from app.ai.rag_chunking import format_isolated_citation_block, sha256_text
from app.ai.security import sanitize_untrusted_text
from app.core.config import AppSettings
from app.core.exceptions import ValidationError
from app.db.models.governance import SystemConfiguration
from app.db.session import tenant_session
from app.observability.metrics import ObservabilityRegistry
from app.repositories.rag import (
    ClientAccessGrantRepository,
    RagChunkRepository,
    RankedChunkHit,
)
from app.services.ai_policy_service import assert_external_provider_authorized
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService

logger = logging.getLogger("clientvault.ai.rag.retrieval")

ABAC_STRICT_CONFIG_KEY = "security.abac_strict_client_grants"

_SOURCE_PERMISSION_REQUIREMENTS: dict[str, tuple[str, ...]] = {
    "invoice": ("documents:read", "reconciliation:read"),
    "document": ("documents:read",),
    "vendor_customer": ("reconciliation:read", "exceptions:read"),
    "accounting_policy": ("reconciliation:read", "documents:read", "exceptions:read"),
    "reconciliation_case": ("reconciliation:read",),
    "exception": ("exceptions:read",),
    "close_record": ("reconciliation:read", "close:signoff"),
    "audit_event": ("audit:read",),
}


@dataclass(frozen=True)
class RetrievedCitation:
    citation_id: str
    chunk_id: uuid.UUID
    rag_document_id: uuid.UUID
    source_type: str
    source_id: uuid.UUID
    client_id: uuid.UUID | None
    period_id: uuid.UUID | None
    title: str
    chunk_index: int
    page_number: int | None
    excerpt: str
    sensitivity_level: str
    lexical_score: float
    dense_score: float
    rrf_score: float
    confidence_score: float
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class HybridRetrievalResult:
    query_hash: str
    top_k: int
    min_confidence: float
    confidence_passed: bool
    top_score: float
    citations: list[RetrievedCitation]
    assembled_context: str
    injection_signals: list[str]
    latency_ms: int


@dataclass(frozen=True)
class GroundedRagAnswer:
    insufficient_evidence: bool
    answer: str
    verified_facts: list[str]
    retrieved_evidence_citations: list[RetrievedCitation]
    model_hypotheses: list[str]
    provider_name: str
    model_name: str
    confidence_passed: bool
    top_score: float
    injection_signals: list[str]


def _filter_permitted_source_types(
    ctx: AuthContext, requested_source_types: list[str] | None
) -> list[str]:
    """Enforce source-type RBAC permissions before querying the RAG index."""
    if requested_source_types:
        allowed: list[str] = []
        for st in requested_source_types:
            req = _SOURCE_PERMISSION_REQUIREMENTS.get(st)
            if req is None:
                raise ValidationError(f"Unsupported RAG source_type '{st}'")
            if any(p in ctx.permissions for p in req):
                allowed.append(st)
        return allowed

    return [
        st
        for st, req in _SOURCE_PERMISSION_REQUIREMENTS.items()
        if any(p in ctx.permissions for p in req)
    ]


def _should_enforce_client_grants(
    session: Session,
    *,
    firm_id: uuid.UUID,
    membership_id: uuid.UUID,
    settings: AppSettings,
) -> bool:
    if settings.rag_abac_strict_client_grants:
        return True
    cfg = session.execute(
        select(SystemConfiguration).where(
            SystemConfiguration.firm_id == firm_id,
            SystemConfiguration.config_key == ABAC_STRICT_CONFIG_KEY,
        )
    ).scalar_one_or_none()
    if cfg is not None and isinstance(cfg.config_value, dict) and bool(
        cfg.config_value.get("strict")
    ):
        return True
    return ClientAccessGrantRepository(session, firm_id).has_grants_for_membership(
        membership_id
    )


def reciprocal_rank_fusion(
    *,
    lexical_hits: list[RankedChunkHit],
    dense_hits: list[RankedChunkHit],
    rrf_k: int = 60,
    lexical_weight: float = 0.5,
    dense_weight: float = 0.5,
) -> list[tuple[RankedChunkHit, float, float, float, float]]:
    """Fuse BM25 lexical and dense cosine rankings via Reciprocal Rank Fusion + calibrated confidence.

    Returns sorted tuples of (hit, lexical_score, dense_score, rrf_score, confidence_score).
    """
    by_chunk: dict[uuid.UUID, dict[str, Any]] = {}

    for rank, hit in enumerate(lexical_hits, start=1):
        entry = by_chunk.setdefault(
            hit.chunk.id,
            {"hit": hit, "lex_score": 0.0, "dense_score": 0.0, "lex_rank": None, "dense_rank": None},
        )
        entry["lex_score"] = hit.score
        entry["lex_rank"] = rank

    for rank, hit in enumerate(dense_hits, start=1):
        entry = by_chunk.setdefault(
            hit.chunk.id,
            {"hit": hit, "lex_score": 0.0, "dense_score": 0.0, "lex_rank": None, "dense_rank": None},
        )
        entry["dense_score"] = hit.score
        entry["dense_rank"] = rank

    max_possible_rrf = (lexical_weight + dense_weight) / (rrf_k + 1.0)
    fused: list[tuple[RankedChunkHit, float, float, float, float]] = []
    for entry in by_chunk.values():
        rrf = 0.0
        if entry["lex_rank"] is not None:
            rrf += lexical_weight / (rrf_k + entry["lex_rank"])
        if entry["dense_rank"] is not None:
            rrf += dense_weight / (rrf_k + entry["dense_rank"])
        rrf_norm = min(1.0, rrf / max_possible_rrf) if max_possible_rrf > 0 else 0.0
        # Calibrated confidence combines dense semantic cosine + lexical BM25 + signal-gated RRF
        lex_signal = min(1.0, entry["lex_score"] * 4.0) if entry["lex_score"] > 0 else 0.0
        dense_signal = max(0.0, min(1.0, entry["dense_score"]))
        signal_gate = max(dense_signal, lex_signal)
        confidence = round(
            (0.55 * dense_signal)
            + (0.30 * lex_signal)
            + (0.15 * rrf_norm * signal_gate),
            4,
        )
        fused.append(
            (
                entry["hit"],
                round(float(entry["lex_score"]), 4),
                round(float(entry["dense_score"]), 4),
                round(rrf, 6),
                confidence,
            )
        )

    fused.sort(key=lambda item: (item[3], item[4]), reverse=True)
    return fused


class RagRetrievalService:
    """Permission-aware Hybrid RAG retrieval and grounded Q&A service."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        settings: AppSettings,
        embedding_provider: EmbeddingProvider,
        model_provider: ModelProvider | None = None,
        observability: ObservabilityRegistry | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._embedder = embedding_provider
        self._model = model_provider
        self._observability = observability

    def retrieve(
        self,
        ctx: AuthContext,
        *,
        query: str,
        top_k: int | None = None,
        client_id: uuid.UUID | None = None,
        period_id: uuid.UUID | None = None,
        source_types: list[str] | None = None,
        min_confidence: float | None = None,
        max_sensitivity: str | None = None,
        log_event: bool = True,
    ) -> HybridRetrievalResult:
        AuthorizationService.authorize_any(
            ctx,
            required_permissions=(
                "documents:read",
                "reconciliation:read",
                "exceptions:read",
                "audit:read",
            ),
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None
        cleaned_query = (query or "").strip()
        if not cleaned_query:
            raise ValidationError("Query text must not be empty")

        resolved_k = top_k or self._settings.rag_top_k_default
        threshold = (
            min_confidence
            if min_confidence is not None
            else self._settings.rag_min_confidence_score
        )
        permitted_sources = _filter_permitted_source_types(ctx, source_types)
        q_hash = sha256_text(cleaned_query)
        start = time.perf_counter()

        if not permitted_sources:
            return HybridRetrievalResult(
                query_hash=q_hash,
                top_k=resolved_k,
                min_confidence=threshold,
                confidence_passed=False,
                top_score=0.0,
                citations=[],
                assembled_context="",
                injection_signals=[],
                latency_ms=0,
            )

        with tenant_session(self._session_factory, firm_id) as ts:
            assert_external_provider_authorized(
                ts,
                firm_id=firm_id,
                settings=self._settings,
                provider=self._embedder,
            )
            enforce_grants = _should_enforce_client_grants(
                ts,
                firm_id=firm_id,
                membership_id=ctx.active_membership_id,
                settings=self._settings,
            )
            emb_res = self._embedder.embed_texts(
                [cleaned_query], timeout_seconds=self._settings.ai_request_timeout_seconds
            )
            query_vec = emb_res.embeddings[0] if emb_res.embeddings else []

            chunk_repo = RagChunkRepository(ts, firm_id)
            candidate_limit = max(resolved_k * 4, 24)
            lex_hits = chunk_repo.lexical_search(
                query_text=cleaned_query,
                actor_membership_id=ctx.active_membership_id,
                actor_role_code=ctx.active_role_code or "",
                enforce_client_grants=enforce_grants,
                client_id=client_id,
                period_id=period_id,
                source_types=permitted_sources,
                max_sensitivity=max_sensitivity,
                limit=candidate_limit,
            )
            dense_hits = chunk_repo.dense_search(
                query_vector=query_vec,
                embedding_dim=emb_res.dimensions,
                actor_membership_id=ctx.active_membership_id,
                actor_role_code=ctx.active_role_code or "",
                enforce_client_grants=enforce_grants,
                client_id=client_id,
                period_id=period_id,
                source_types=permitted_sources,
                max_sensitivity=max_sensitivity,
                max_candidates=self._settings.rag_max_dense_candidates,
                limit=candidate_limit,
            )

            fused = reciprocal_rank_fusion(
                lexical_hits=lex_hits,
                dense_hits=dense_hits,
                rrf_k=self._settings.rag_rrf_k,
            )
            filtered = [item for item in fused if item[4] >= threshold][:resolved_k]

            citations: list[RetrievedCitation] = []
            context_blocks: list[str] = []
            signals: list[str] = []
            for idx, (hit, lex_s, dense_s, rrf_s, conf_s) in enumerate(filtered, start=1):
                cid_label = f"C{idx}"
                page_num = (hit.chunk.metadata_json or {}).get("page_number")
                block, block_signals = format_isolated_citation_block(
                    citation_id=cid_label,
                    source_type=hit.document.source_type,
                    source_id=str(hit.document.source_id),
                    title=hit.document.title,
                    chunk_index=hit.chunk.chunk_index,
                    content_text=hit.chunk.content_text,
                    page_number=int(page_num) if page_num is not None else None,
                )
                context_blocks.append(block)
                for sig in block_signals:
                    if sig not in signals:
                        signals.append(sig)
                citations.append(
                    RetrievedCitation(
                        citation_id=cid_label,
                        chunk_id=hit.chunk.id,
                        rag_document_id=hit.document.id,
                        source_type=hit.document.source_type,
                        source_id=hit.document.source_id,
                        client_id=hit.document.client_id,
                        period_id=hit.document.period_id,
                        title=hit.document.title,
                        chunk_index=hit.chunk.chunk_index,
                        page_number=int(page_num) if page_num is not None else None,
                        excerpt=hit.chunk.content_text[:400],
                        sensitivity_level=hit.document.sensitivity_level,
                        lexical_score=lex_s,
                        dense_score=dense_s,
                        rrf_score=rrf_s,
                        confidence_score=conf_s,
                        metadata=dict(hit.chunk.metadata_json or {}),
                    )
                )

            top_score = max((c.confidence_score for c in citations), default=0.0)
            confidence_passed = len(citations) > 0 and top_score >= threshold
            elapsed_ms = max(0, int((time.perf_counter() - start) * 1000))

            retrieval_log_id: uuid.UUID | None = None
            if log_event:
                log_row = chunk_repo.log_retrieval(
                    actor_membership_id=ctx.active_membership_id,
                    query_hash=q_hash,
                    source_types=permitted_sources,
                    client_id=client_id,
                    top_k=resolved_k,
                    retrieved_count=len(citations),
                    top_score=Decimal(f"{top_score:.4f}"),
                    confidence_passed=confidence_passed,
                    retrieved_chunk_ids=[str(c.chunk_id) for c in citations],
                    latency_ms=elapsed_ms,
                )
                retrieval_log_id = log_row.id

            if self._observability is not None:
                self._observability.record_trace(
                    firm_id=firm_id,
                    actor_membership_id=ctx.active_membership_id,
                    operation_type="rag_retrieval",
                    provider_name=self._embedder.provider_name,
                    model_name=emb_res.model_name,
                    model_version=str(emb_res.dimensions),
                    prompt_version="rag-hybrid-v1",
                    rag_retrieval_log_id=retrieval_log_id,
                    latency_ms=elapsed_ms,
                    status="succeeded",
                    rag_metadata={
                        "query_hash": q_hash,
                        "top_k": resolved_k,
                        "lexical_candidates": len(lex_hits),
                        "dense_candidates": len(dense_hits),
                        "fused_citations": len(citations),
                        "top_score": round(top_score, 4),
                        "confidence_passed": confidence_passed,
                        "injection_signal_count": len(signals),
                    },
                    session=ts,
                )

            return HybridRetrievalResult(
                query_hash=q_hash,
                top_k=resolved_k,
                min_confidence=threshold,
                confidence_passed=confidence_passed,
                top_score=top_score,
                citations=citations,
                assembled_context="\n\n".join(context_blocks),
                injection_signals=signals,
                latency_ms=elapsed_ms,
            )

    def answer_query(
        self,
        ctx: AuthContext,
        *,
        query: str,
        top_k: int | None = None,
        client_id: uuid.UUID | None = None,
        period_id: uuid.UUID | None = None,
        source_types: list[str] | None = None,
        min_confidence: float | None = None,
    ) -> GroundedRagAnswer:
        """Assemble grounded answer strictly from authorized citations; refuse fabrication on weak evidence."""
        retrieval = self.retrieve(
            ctx,
            query=query,
            top_k=top_k,
            client_id=client_id,
            period_id=period_id,
            source_types=source_types,
            min_confidence=min_confidence,
        )

        if not retrieval.confidence_passed or not retrieval.citations:
            return GroundedRagAnswer(
                insufficient_evidence=True,
                answer=(
                    "Insufficient verified supporting evidence was retrieved above the relevance threshold "
                    "to answer this financial query without fabrication."
                ),
                verified_facts=[],
                retrieved_evidence_citations=[],
                model_hypotheses=[],
                provider_name="deterministic_gate",
                model_name="none",
                confidence_passed=False,
                top_score=retrieval.top_score,
                injection_signals=retrieval.injection_signals,
            )

        verified_facts = [
            f"[{c.citation_id}] {c.title} ({c.source_type}:{c.source_id}, confidence={c.confidence_score:.2f})"
            for c in retrieval.citations
        ]

        # Attempt LLM synthesis only if model_provider is configured, available, and firm-authorized
        if self._model is not None and self._model.provider_name != "disabled":
            health = self._model.health_check()
            if health.available:
                firm_id = ctx.active_firm_id
                assert firm_id is not None
                with tenant_session(self._session_factory, firm_id) as ts:
                    assert_external_provider_authorized(
                        ts,
                        firm_id=firm_id,
                        settings=self._settings,
                        provider=self._model,
                    )
                safe_query = sanitize_untrusted_text(query, max_chars=2000).fenced_prompt_input
                system_prompt = (
                    "You are ClientVault's grounded financial close assistant. "
                    "Answer strictly using the cited evidence blocks. Never invent numbers, dates, or policies. "
                    "Return JSON with keys: 'answer' (string citing [C1], [C2] etc.), "
                    "'verified_facts' (list of strings), 'hypotheses' (list of clearly labeled hypotheses), "
                    "and 'insufficient_evidence' (boolean)."
                )
                user_prompt = (
                    f"Question:\n{safe_query}\n\n"
                    f"Authorized Retrieved Evidence:\n{retrieval.assembled_context}"
                )
                try:
                    res = self._model.generate_structured_json(
                        task="rag_grounded_qa",
                        model_name=self._settings.ai_analysis_model,
                        system_prompt=system_prompt,
                        user_content=user_prompt,
                        timeout_seconds=self._settings.ai_request_timeout_seconds,
                    )
                    if self._observability is not None:
                        self._observability.record_ai_usage(
                            prompt_tokens=res.usage.prompt_tokens,
                            completion_tokens=res.usage.completion_tokens,
                            estimated_cost_usd=res.usage.estimated_cost_usd,
                            success=True,
                        )
                        self._observability.record_trace(
                            firm_id=ctx.active_firm_id,
                            actor_membership_id=ctx.active_membership_id,
                            operation_type="rag_retrieval",
                            provider_name=res.provider_name,
                            model_name=res.model_name,
                            model_version=res.model_version,
                            prompt_version="rag-grounded-qa-v1",
                            prompt_tokens=res.usage.prompt_tokens,
                            completion_tokens=res.usage.completion_tokens,
                            estimated_cost_usd=res.usage.estimated_cost_usd,
                            latency_ms=res.latency_ms,
                            status="succeeded",
                            rag_metadata={
                                "query_hash": retrieval.query_hash,
                                "citation_count": len(retrieval.citations),
                                "top_score": round(retrieval.top_score, 4),
                            },
                        )
                    parsed = res.parsed_json or {}
                    llm_answer = str(parsed.get("answer") or "").strip()
                    llm_facts = [
                        str(x) for x in (parsed.get("verified_facts") or []) if str(x).strip()
                    ]
                    llm_hyps = [
                        str(x) for x in (parsed.get("hypotheses") or []) if str(x).strip()
                    ]
                    insuff = bool(parsed.get("insufficient_evidence", False))
                    if llm_answer:
                        return GroundedRagAnswer(
                            insufficient_evidence=insuff,
                            answer=llm_answer,
                            verified_facts=llm_facts or verified_facts,
                            retrieved_evidence_citations=retrieval.citations,
                            model_hypotheses=llm_hyps,
                            provider_name=res.provider_name,
                            model_name=res.model_name,
                            confidence_passed=True,
                            top_score=retrieval.top_score,
                            injection_signals=retrieval.injection_signals,
                        )
                except Exception as exc:
                    logger.warning(
                        "Grounded RAG LLM synthesis fell back to deterministic citations (%s)",
                        type(exc).__name__,
                    )

        # Deterministic citation-backed summary when LLM is disabled or unavailable
        summary_lines = [
            f"[{c.citation_id}] ({c.source_type}) {c.title}: {c.excerpt[:220]}"
            for c in retrieval.citations[:3]
        ]
        return GroundedRagAnswer(
            insufficient_evidence=False,
            answer="Retrieved verified evidence:\n" + "\n".join(summary_lines),
            verified_facts=verified_facts,
            retrieved_evidence_citations=retrieval.citations,
            model_hypotheses=[],
            provider_name="deterministic_retrieval",
            model_name="hybrid_rrf_v1",
            confidence_passed=True,
            top_score=retrieval.top_score,
            injection_signals=retrieval.injection_signals,
        )
