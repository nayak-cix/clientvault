"""Tenant-scoped repositories for accounting policies, ABAC grants, RAG documents, chunks, and retrieval logs."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.ai.embeddings import cosine_similarity
from app.db.models.rag import (
    AccountingPolicy,
    ClientAccessGrant,
    RagChunk,
    RagDocument,
    RagRetrievalLog,
)
from app.repositories.base import TenantScopedRepository

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "how",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
    }
)
_ALNUM_TOKEN_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)


@dataclass(frozen=True)
class RankedChunkHit:
    chunk: RagChunk
    document: RagDocument
    score: float


def build_safe_or_tsquery(query_text: str) -> str | None:
    """Build a syntax-safe PostgreSQL OR tsquery string from natural language / reference IDs."""
    raw_tokens = _ALNUM_TOKEN_RE.findall((query_text or "").lower())
    filtered: list[str] = []
    seen: set[str] = set()
    for tok in raw_tokens:
        if len(tok) < 2 and not tok.isdigit():
            continue
        if tok in _STOPWORDS:
            continue
        if tok not in seen:
            seen.add(tok)
            filtered.append(tok)
    if not filtered:
        # Fall back to all alphanumeric tokens if every token was a stopword
        for tok in raw_tokens:
            if tok not in seen:
                seen.add(tok)
                filtered.append(tok)
    if not filtered:
        return None
    return " | ".join(filtered[:24])


class AccountingPolicyRepository(TenantScopedRepository[AccountingPolicy]):
    model = AccountingPolicy

    def create_policy(
        self,
        *,
        client_id: uuid.UUID | None,
        policy_code: str,
        title: str,
        category: str,
        content_text: str,
        effective_from: date | None,
        effective_to: date | None,
        version: int,
        status: str,
        sensitivity_level: str,
        allowed_roles: list[str],
        created_by_membership_id: uuid.UUID | None,
    ) -> AccountingPolicy:
        row = AccountingPolicy(
            firm_id=self.firm_id,
            client_id=client_id,
            policy_code=policy_code.strip(),
            title=title.strip(),
            category=category,
            content_text=content_text.strip(),
            effective_from=effective_from,
            effective_to=effective_to,
            version=version,
            status=status,
            sensitivity_level=sensitivity_level,
            allowed_roles=list(allowed_roles),
            created_by_membership_id=created_by_membership_id,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def get_by_id(
        self, policy_id: uuid.UUID, *, for_update: bool = False
    ) -> AccountingPolicy | None:
        stmt = select(AccountingPolicy).where(
            AccountingPolicy.firm_id == self.firm_id,
            AccountingPolicy.id == policy_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def list_policies(
        self,
        *,
        client_id: uuid.UUID | None = None,
        status: str | None = None,
    ) -> list[AccountingPolicy]:
        stmt = select(AccountingPolicy).where(AccountingPolicy.firm_id == self.firm_id)
        if client_id is not None:
            stmt = stmt.where(
                or_(
                    AccountingPolicy.client_id == client_id,
                    AccountingPolicy.client_id.is_(None),
                )
            )
        if status is not None:
            stmt = stmt.where(AccountingPolicy.status == status)
        stmt = stmt.order_by(
            AccountingPolicy.policy_code.asc(), AccountingPolicy.version.desc()
        )
        return list(self.session.execute(stmt).scalars())


class ClientAccessGrantRepository(TenantScopedRepository[ClientAccessGrant]):
    model = ClientAccessGrant

    def upsert_grant(
        self,
        *,
        membership_id: uuid.UUID,
        client_id: uuid.UUID,
        access_level: str,
        granted_by_membership_id: uuid.UUID | None,
    ) -> ClientAccessGrant:
        existing = self.session.execute(
            select(ClientAccessGrant).where(
                ClientAccessGrant.firm_id == self.firm_id,
                ClientAccessGrant.membership_id == membership_id,
                ClientAccessGrant.client_id == client_id,
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.access_level = access_level
            existing.granted_by_membership_id = granted_by_membership_id
            self.session.flush()
            return existing
        row = ClientAccessGrant(
            firm_id=self.firm_id,
            membership_id=membership_id,
            client_id=client_id,
            access_level=access_level,
            granted_by_membership_id=granted_by_membership_id,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def revoke_grant(
        self, *, membership_id: uuid.UUID, client_id: uuid.UUID
    ) -> bool:
        res = self.session.execute(
            delete(ClientAccessGrant).where(
                ClientAccessGrant.firm_id == self.firm_id,
                ClientAccessGrant.membership_id == membership_id,
                ClientAccessGrant.client_id == client_id,
            )
        )
        return (res.rowcount or 0) > 0

    def list_grants(
        self,
        *,
        membership_id: uuid.UUID | None = None,
        client_id: uuid.UUID | None = None,
    ) -> list[ClientAccessGrant]:
        stmt = select(ClientAccessGrant).where(
            ClientAccessGrant.firm_id == self.firm_id
        )
        if membership_id is not None:
            stmt = stmt.where(ClientAccessGrant.membership_id == membership_id)
        if client_id is not None:
            stmt = stmt.where(ClientAccessGrant.client_id == client_id)
        return list(
            self.session.execute(
                stmt.order_by(ClientAccessGrant.created_at.asc())
            ).scalars()
        )

    def has_grants_for_membership(self, membership_id: uuid.UUID) -> bool:
        cnt = self.session.execute(
            select(func.count(ClientAccessGrant.id)).where(
                ClientAccessGrant.firm_id == self.firm_id,
                ClientAccessGrant.membership_id == membership_id,
            )
        ).scalar_one()
        return int(cnt) > 0


class RagDocumentRepository(TenantScopedRepository[RagDocument]):
    model = RagDocument

    def get_by_source(
        self,
        *,
        source_type: str,
        source_id: uuid.UUID,
        for_update: bool = False,
    ) -> RagDocument | None:
        stmt = select(RagDocument).where(
            RagDocument.firm_id == self.firm_id,
            RagDocument.source_type == source_type,
            RagDocument.source_id == source_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def upsert_document(
        self,
        *,
        client_id: uuid.UUID | None,
        period_id: uuid.UUID | None,
        source_type: str,
        source_id: uuid.UUID,
        title: str,
        normalized_text: str,
        content_hash: str,
        sensitivity_level: str = "standard",
        allowed_roles: list[str] | None = None,
        allowed_membership_ids: list[str] | None = None,
        metadata_json: dict[str, Any] | None = None,
        source_updated_at: datetime | None = None,
    ) -> tuple[RagDocument, bool]:
        """Insert or update RagDocument; returns (row, needs_rechunk_and_embed)."""
        roles = sorted(set(allowed_roles or []))
        members = sorted(set(allowed_membership_ids or []))
        meta = dict(metadata_json or {})
        existing = self.get_by_source(
            source_type=source_type, source_id=source_id, for_update=True
        )
        if existing is not None:
            content_changed = (
                existing.content_hash != content_hash
                or existing.deleted_at is not None
                or existing.sync_status != "indexed"
            )
            existing.client_id = client_id
            existing.period_id = period_id
            existing.title = title[:255]
            existing.normalized_text = normalized_text
            existing.content_hash = content_hash
            existing.sensitivity_level = sensitivity_level
            existing.allowed_roles = roles
            existing.allowed_membership_ids = members
            existing.metadata_json = meta
            existing.sync_status = "indexed"
            existing.source_updated_at = source_updated_at
            existing.deleted_at = None
            self.session.flush()
            return existing, content_changed

        row = RagDocument(
            firm_id=self.firm_id,
            client_id=client_id,
            period_id=period_id,
            source_type=source_type,
            source_id=source_id,
            title=title[:255],
            normalized_text=normalized_text,
            content_hash=content_hash,
            sensitivity_level=sensitivity_level,
            allowed_roles=roles,
            allowed_membership_ids=members,
            metadata_json=meta,
            sync_status="indexed",
            source_updated_at=source_updated_at,
            deleted_at=None,
        )
        self.session.add(row)
        self.session.flush()
        return row, True

    def soft_delete_source(
        self, *, source_type: str, source_id: uuid.UUID
    ) -> bool:
        doc = self.get_by_source(
            source_type=source_type, source_id=source_id, for_update=True
        )
        if doc is None:
            return False
        doc.sync_status = "deleted"
        doc.deleted_at = datetime.now(timezone.utc)
        self.session.execute(
            delete(RagChunk).where(
                RagChunk.firm_id == self.firm_id,
                RagChunk.rag_document_id == doc.id,
            )
        )
        self.session.flush()
        return True


class RagChunkRepository(TenantScopedRepository[RagChunk]):
    model = RagChunk

    def replace_chunks(
        self,
        *,
        rag_document: RagDocument,
        chunks: list[dict[str, Any]],
    ) -> list[RagChunk]:
        """Atomically replace all chunks for a RagDocument within the active tenant transaction."""
        self.session.execute(
            delete(RagChunk).where(
                RagChunk.firm_id == self.firm_id,
                RagChunk.rag_document_id == rag_document.id,
            )
        )
        created: list[RagChunk] = []
        for item in chunks:
            row = RagChunk(
                firm_id=self.firm_id,
                rag_document_id=rag_document.id,
                client_id=rag_document.client_id,
                period_id=rag_document.period_id,
                source_type=rag_document.source_type,
                source_id=rag_document.source_id,
                chunk_index=item["chunk_index"],
                content_text=item["content_text"],
                content_hash=item["content_hash"],
                token_count=item["token_count"],
                metadata_json=item["metadata_json"],
                search_tsv=func.to_tsvector("english", item["content_text"]),
                embedding_provider=item["embedding_provider"],
                embedding_model=item["embedding_model"],
                embedding_dim=item["embedding_dim"],
                embedding_vector=item["embedding_vector"],
            )
            self.session.add(row)
            created.append(row)
        self.session.flush()
        return created

    def count_chunks_for_document(self, rag_document_id: uuid.UUID) -> int:
        cnt = self.session.execute(
            select(func.count(RagChunk.id)).where(
                RagChunk.firm_id == self.firm_id,
                RagChunk.rag_document_id == rag_document_id,
            )
        ).scalar_one()
        return int(cnt)

    def _apply_abac_and_metadata_filters(
        self,
        stmt: Any,
        *,
        actor_membership_id: uuid.UUID,
        actor_role_code: str,
        enforce_client_grants: bool,
        client_id: uuid.UUID | None,
        period_id: uuid.UUID | None,
        source_types: list[str] | None,
        max_sensitivity: str | None = None,
    ) -> Any:
        stmt = stmt.where(
            RagChunk.firm_id == self.firm_id,
            RagDocument.firm_id == self.firm_id,
            RagDocument.id == RagChunk.rag_document_id,
            RagDocument.deleted_at.is_(None),
            RagDocument.sync_status == "indexed",
        )
        if client_id is not None:
            stmt = stmt.where(
                or_(
                    RagDocument.client_id == client_id,
                    # Firm-wide accounting policies have client_id IS NULL
                    (RagDocument.client_id.is_(None) & (RagDocument.source_type == "accounting_policy")),
                )
            )
        if period_id is not None:
            stmt = stmt.where(
                or_(
                    RagDocument.period_id == period_id,
                    RagDocument.period_id.is_(None),
                )
            )
        if source_types:
            stmt = stmt.where(RagDocument.source_type.in_(source_types))

        # Document-level role & membership ABAC enforced inside SQL
        role_filter = or_(
            func.jsonb_array_length(RagDocument.allowed_roles) == 0,
            RagDocument.allowed_roles.contains([actor_role_code]),
        )
        member_filter = or_(
            func.jsonb_array_length(RagDocument.allowed_membership_ids) == 0,
            RagDocument.allowed_membership_ids.contains([str(actor_membership_id)]),
        )
        stmt = stmt.where(role_filter, member_filter)

        # Sensitivity gate: non-admin/non-partner roles cannot retrieve 'confidential' unless explicitly allowed
        if actor_role_code not in ("firm_admin", "partner_approver"):
            stmt = stmt.where(
                or_(
                    RagDocument.sensitivity_level != "confidential",
                    RagDocument.allowed_roles.contains([actor_role_code]),
                    RagDocument.allowed_membership_ids.contains([str(actor_membership_id)]),
                )
            )
        if max_sensitivity == "standard":
            stmt = stmt.where(RagDocument.sensitivity_level == "standard")
        elif max_sensitivity == "restricted":
            stmt = stmt.where(
                RagDocument.sensitivity_level.in_(("standard", "restricted"))
            )

        # Client-level ABAC grants enforced inside SQL when active for actor
        if enforce_client_grants and actor_role_code not in (
            "firm_admin",
            "partner_approver",
        ):
            grant_exists = (
                select(ClientAccessGrant.id)
                .where(
                    ClientAccessGrant.firm_id == self.firm_id,
                    ClientAccessGrant.membership_id == actor_membership_id,
                    ClientAccessGrant.client_id == RagDocument.client_id,
                )
                .exists()
            )
            stmt = stmt.where(
                or_(
                    RagDocument.client_id.is_(None),
                    grant_exists,
                )
            )
        return stmt

    def lexical_search(
        self,
        *,
        query_text: str,
        actor_membership_id: uuid.UUID,
        actor_role_code: str,
        enforce_client_grants: bool,
        client_id: uuid.UUID | None = None,
        period_id: uuid.UUID | None = None,
        source_types: list[str] | None = None,
        max_sensitivity: str | None = None,
        limit: int = 30,
    ) -> list[RankedChunkHit]:
        tsq_expr = build_safe_or_tsquery(query_text)
        if tsq_expr is None:
            return []

        tsq = func.to_tsquery("english", tsq_expr)
        rank_expr = func.ts_rank_cd(RagChunk.search_tsv, tsq, 32).label("lex_score")
        stmt = select(RagChunk, RagDocument, rank_expr).where(
            RagChunk.search_tsv.op("@@")(tsq)
        )
        stmt = self._apply_abac_and_metadata_filters(
            stmt,
            actor_membership_id=actor_membership_id,
            actor_role_code=actor_role_code,
            enforce_client_grants=enforce_client_grants,
            client_id=client_id,
            period_id=period_id,
            source_types=source_types,
            max_sensitivity=max_sensitivity,
        )
        stmt = stmt.order_by(rank_expr.desc(), RagChunk.created_at.desc()).limit(limit)
        rows = self.session.execute(stmt).all()
        return [
            RankedChunkHit(chunk=chunk, document=doc, score=float(score or 0.0))
            for chunk, doc, score in rows
        ]

    def dense_search(
        self,
        *,
        query_vector: list[float],
        embedding_dim: int,
        actor_membership_id: uuid.UUID,
        actor_role_code: str,
        enforce_client_grants: bool,
        client_id: uuid.UUID | None = None,
        period_id: uuid.UUID | None = None,
        source_types: list[str] | None = None,
        max_sensitivity: str | None = None,
        max_candidates: int = 2000,
        limit: int = 30,
    ) -> list[RankedChunkHit]:
        if not query_vector or embedding_dim <= 0:
            return []

        stmt = select(RagChunk, RagDocument).where(
            RagChunk.embedding_dim == embedding_dim
        )
        stmt = self._apply_abac_and_metadata_filters(
            stmt,
            actor_membership_id=actor_membership_id,
            actor_role_code=actor_role_code,
            enforce_client_grants=enforce_client_grants,
            client_id=client_id,
            period_id=period_id,
            source_types=source_types,
            max_sensitivity=max_sensitivity,
        )
        stmt = stmt.order_by(RagChunk.created_at.desc()).limit(max_candidates)
        rows = self.session.execute(stmt).all()

        scored: list[RankedChunkHit] = []
        for chunk, doc in rows:
            sim = cosine_similarity(query_vector, list(chunk.embedding_vector))
            if sim > 0.0:
                scored.append(RankedChunkHit(chunk=chunk, document=doc, score=sim))
        scored.sort(key=lambda item: item.score, reverse=True)
        return scored[:limit]

    def log_retrieval(
        self,
        *,
        actor_membership_id: uuid.UUID | None,
        query_hash: str,
        source_types: list[str],
        client_id: uuid.UUID | None,
        top_k: int,
        retrieved_count: int,
        top_score: Decimal | None,
        confidence_passed: bool,
        retrieved_chunk_ids: list[str],
        latency_ms: int,
    ) -> RagRetrievalLog:
        row = RagRetrievalLog(
            firm_id=self.firm_id,
            actor_membership_id=actor_membership_id,
            query_hash=query_hash,
            source_types=source_types,
            client_id=client_id,
            top_k=top_k,
            retrieved_count=retrieved_count,
            top_score=top_score,
            confidence_passed=confidence_passed,
            retrieved_chunk_ids=retrieved_chunk_ids,
            latency_ms=latency_ms,
        )
        self.session.add(row)
        self.session.flush()
        return row
