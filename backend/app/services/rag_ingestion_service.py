"""Tenant-aware RAG knowledge ingestion, source normalization, ABAC policy sync, and index lifecycle."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.embeddings import EmbeddingProvider
from app.ai.rag_chunking import (
    chunk_text_with_provenance,
    normalize_financial_text,
    sha256_text,
)
from app.core.config import AppSettings
from app.core.currencies import group_amounts_by_currency
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.logging import redact_sensitive_data
from app.db.models.accounting import (
    AccountingPeriod,
    Client,
    CloseChecklistItem,
    FinancialAccount,
    Transaction,
)
from app.db.models.ai import DocumentOcrResult, ExtractionRun
from app.db.models.governance import AuditEvent
from app.db.models.operations import (
    Comment,
    Document,
    ExceptionRecord,
    InvestigationRecord,
    ReconciliationMatch,
    ReconciliationRun,
)
from app.db.models.rag import AccountingPolicy, ClientAccessGrant, RagDocument
from app.db.models.tenant import FirmMembership
from app.db.session import tenant_session
from app.observability.metrics import ObservabilityRegistry
from app.repositories.clients import ClientRepository
from app.repositories.rag import (
    AccountingPolicyRepository,
    ClientAccessGrantRepository,
    RagChunkRepository,
    RagDocumentRepository,
)
from app.security.audit import AuditService
from app.services.ai_policy_service import assert_external_provider_authorized
from app.services.auth_service import AuthContext
from app.services.authorization_service import AuthorizationService

logger = logging.getLogger("clientvault.ai.rag.ingestion")

ALL_RAG_SOURCE_TYPES: tuple[str, ...] = (
    "invoice",
    "document",
    "vendor_customer",
    "accounting_policy",
    "reconciliation_case",
    "exception",
    "close_record",
    "audit_event",
)

_INVOICE_DOC_CATEGORIES = frozenset(
    {
        "sales_invoice",
        "purchase_invoice",
        "credit_note",
        "debit_note",
        "receipt",
        "expense_statement",
    }
)

_RELEVANT_AUDIT_ENTITIES = frozenset(
    {
        "client",
        "accounting_period",
        "transaction",
        "document",
        "exception",
        "reconciliation_run",
        "reconciliation_match",
        "extraction_run",
        "accounting_policy",
    }
)


@dataclass(frozen=True)
class SourceDocumentRecord:
    """Normalized source representation prepared for chunking and embedding."""

    source_type: str
    source_id: uuid.UUID
    client_id: uuid.UUID | None
    period_id: uuid.UUID | None
    title: str
    raw_text: str
    sensitivity_level: str = "standard"
    allowed_roles: tuple[str, ...] = ()
    allowed_membership_ids: tuple[str, ...] = ()
    metadata: dict[str, Any] | None = None
    source_updated_at: datetime | None = None


@dataclass(frozen=True)
class RagSyncSummary:
    indexed_count: int
    skipped_unchanged_count: int
    deleted_count: int
    chunk_count: int
    source_types_synced: list[str]


def deterministic_vendor_source_id(
    firm_id: uuid.UUID, client_id: uuid.UUID, counterparty_name: str
) -> uuid.UUID:
    """Stable deterministic UUIDv5 for synthesized vendor/customer entity profiles."""
    normalized = " ".join(counterparty_name.strip().lower().split())
    return uuid.uuid5(firm_id, f"clientvault.vendor:{client_id}:{normalized}")


def _format_json_summary(obj: Any) -> str:
    if obj is None:
        return ""
    if isinstance(obj, dict):
        parts = []
        for k, v in obj.items():
            if v is not None and v != [] and v != {}:
                parts.append(f"{k}: {_format_json_summary(v)}")
        return "; ".join(parts)
    if isinstance(obj, list):
        return ", ".join(_format_json_summary(x) for x in obj if x is not None)
    return str(obj)


def _build_source_record_for_document(
    session: Session, firm_id: uuid.UUID, doc: Document
) -> SourceDocumentRecord | None:
    if doc.deleted_at is not None or doc.scan_status != "clean":
        return None
    ocr = session.execute(
        select(DocumentOcrResult)
        .where(
            DocumentOcrResult.firm_id == firm_id,
            DocumentOcrResult.document_id == doc.id,
        )
        .order_by(DocumentOcrResult.created_at.desc())
    ).scalars().first()
    if ocr is None or not ocr.normalized_pages:
        return None

    page_sections: list[str] = []
    for page in ocr.normalized_pages:
        if not isinstance(page, dict):
            continue
        pnum = page.get("page_number", 1)
        ptext = str(page.get("raw_text") or "").strip()
        if ptext:
            page_sections.append(f"[Page {pnum}]\n{ptext}")
    if not page_sections:
        return None

    body = (
        f"Document: {doc.original_filename}\n"
        f"Category: {doc.document_category} | MIME: {doc.mime_type} | SHA256: {doc.sha256_digest}\n\n"
        + "\n\n".join(page_sections)
    )
    return SourceDocumentRecord(
        source_type="document",
        source_id=doc.id,
        client_id=doc.client_id,
        period_id=doc.period_id,
        title=f"Document: {doc.original_filename}",
        raw_text=body,
        metadata={
            "document_id": str(doc.id),
            "document_category": doc.document_category,
            "original_filename": doc.original_filename,
            "ocr_result_id": str(ocr.id),
            "page_count": ocr.page_count,
        },
        source_updated_at=doc.created_at,
    )


def _build_source_record_for_invoice_run(
    session: Session, firm_id: uuid.UUID, run: ExtractionRun
) -> SourceDocumentRecord | None:
    if run.document_category not in _INVOICE_DOC_CATEGORIES or run.status == "rejected":
        return None
    doc = session.execute(
        select(Document).where(
            Document.firm_id == firm_id,
            Document.id == run.document_id,
            Document.deleted_at.is_(None),
        )
    ).scalar_one_or_none()
    if doc is None:
        return None

    payload = run.effective_payload or {}
    inv_no = payload.get("invoice_number") or doc.original_filename
    counterparty = payload.get("counterparty_name") or payload.get("merchant") or "Unknown"
    lines = [
        f"Financial {run.document_category}: {inv_no}",
        f"Counterparty: {counterparty}",
        f"Status: {run.status} | Validation Passed: {run.validation_passed}",
        f"Currency: {payload.get('currency')} | Subtotal: {payload.get('subtotal')} | Tax: {payload.get('tax_amount')} | Total: {payload.get('total') if payload.get('total') is not None else payload.get('total_amount')}",
        f"Issue Date: {payload.get('issue_date')} | Due Date: {payload.get('due_date')}",
    ]
    line_items = payload.get("line_items") or []
    if isinstance(line_items, list) and line_items:
        lines.append("Line Items:")
        for idx, item in enumerate(line_items, start=1):
            if isinstance(item, dict):
                lines.append(
                    f"  {idx}. {item.get('description', '')} | qty={item.get('quantity')} | unit_price={item.get('unit_price')} | amount={item.get('amount')}"
                )
    findings = (run.validation_summary or {}).get("findings") or []
    if findings:
        lines.append("Validation Findings: " + _format_json_summary(findings))

    return SourceDocumentRecord(
        source_type="invoice",
        source_id=run.id,
        client_id=doc.client_id,
        period_id=doc.period_id,
        title=f"{run.document_category}: {inv_no} ({counterparty})",
        raw_text="\n".join(lines),
        metadata={
            "extraction_run_id": str(run.id),
            "document_id": str(doc.id),
            "document_category": run.document_category,
            "invoice_number": inv_no,
            "counterparty_name": counterparty,
            "validation_passed": run.validation_passed,
        },
        source_updated_at=run.updated_at,
    )


def _build_vendor_customer_records(
    session: Session, firm_id: uuid.UUID, *, client_id: uuid.UUID | None = None
) -> list[SourceDocumentRecord]:
    tx_stmt = select(Transaction).where(Transaction.firm_id == firm_id)
    if client_id is not None:
        tx_stmt = tx_stmt.where(Transaction.client_id == client_id)
    txs = list(session.execute(tx_stmt).scalars())

    grouped: dict[tuple[uuid.UUID, str], list[Transaction]] = {}
    for tx in txs:
        cp = (tx.counterparty_name or "").strip()
        if not cp:
            continue
        key = (tx.client_id, " ".join(cp.lower().split()))
        grouped.setdefault(key, []).append(tx)

    clients_map: dict[uuid.UUID, Client] = {
        c.id: c
        for c in session.execute(
            select(Client).where(Client.firm_id == firm_id)
        ).scalars()
    }

    records: list[SourceDocumentRecord] = []
    for (cid, norm_cp), group_txs in grouped.items():
        display_name = group_txs[0].counterparty_name or norm_cp
        client = clients_map.get(cid)
        client_label = client.legal_name if client else str(cid)
        grouped_totals = group_amounts_by_currency([(t.currency, t.amount) for t in group_txs])
        currencies = list(grouped_totals.keys())
        currency_summary = ", ".join(f"{cur} {amt}" for cur, amt in grouped_totals.items()) or "none"
        latest_date = max(t.transaction_date for t in group_txs)
        sample_refs = [t.external_transaction_ref for t in group_txs[:10]]
        tx_ids = [str(t.id) for t in group_txs[:25]]
        text = (
            f"Vendor/Customer Counterparty Profile: {display_name}\n"
            f"Client: {client_label} ({client.client_code if client else ''})\n"
            f"Transaction Count: {len(group_txs)} | Currencies: {', '.join(currencies)} | Currency Totals: {currency_summary}\n"
            f"Latest Transaction Date: {latest_date}\n"
            f"Sample Transaction References: {', '.join(sample_refs)}\n"
            f"Source Transaction IDs: {', '.join(tx_ids)}\n"
            f"Descriptions: {'; '.join({t.description[:120] for t in group_txs[:8]})}"
        )
        sid = deterministic_vendor_source_id(firm_id, cid, display_name)
        records.append(
            SourceDocumentRecord(
                source_type="vendor_customer",
                source_id=sid,
                client_id=cid,
                period_id=None,
                title=f"Counterparty: {display_name} ({client_label})",
                raw_text=text,
                metadata={
                    "counterparty_name": display_name,
                    "client_id": str(cid),
                    "transaction_count": len(group_txs),
                    "currencies": currencies,
                    "totals_by_currency": {cur: str(amt) for cur, amt in grouped_totals.items()},
                    "transaction_ids": tx_ids,
                },
                source_updated_at=max(t.created_at for t in group_txs),
            )
        )
    return records


def _build_source_record_for_policy(policy: AccountingPolicy) -> SourceDocumentRecord | None:
    if policy.status != "active":
        return None
    text = (
        f"Accounting Policy [{policy.policy_code} v{policy.version}]: {policy.title}\n"
        f"Category: {policy.category} | Effective: {policy.effective_from} to {policy.effective_to}\n\n"
        f"{policy.content_text}"
    )
    return SourceDocumentRecord(
        source_type="accounting_policy",
        source_id=policy.id,
        client_id=policy.client_id,
        period_id=None,
        title=f"Policy {policy.policy_code} v{policy.version}: {policy.title}",
        raw_text=text,
        sensitivity_level=policy.sensitivity_level,
        allowed_roles=tuple(policy.allowed_roles or []),
        metadata={
            "policy_id": str(policy.id),
            "policy_code": policy.policy_code,
            "version": policy.version,
            "category": policy.category,
        },
        source_updated_at=policy.updated_at,
    )


def _build_source_record_for_reconciliation(
    session: Session, firm_id: uuid.UUID, run: ReconciliationRun
) -> SourceDocumentRecord:
    acc = session.execute(
        select(FinancialAccount).where(
            FinancialAccount.firm_id == firm_id,
            FinancialAccount.id == run.financial_account_id,
        )
    ).scalar_one_or_none()
    matches = list(
        session.execute(
            select(ReconciliationMatch).where(
                ReconciliationMatch.firm_id == firm_id,
                ReconciliationMatch.reconciliation_run_id == run.id,
            )
        ).scalars()
    )
    lines = [
        f"Reconciliation Run {run.id} | Account: {acc.account_name if acc else run.financial_account_id}",
        f"Status: {run.run_status} | Currency: {run.currency}",
        f"Source Total: {run.total_source_amount} | Ledger Total: {run.total_ledger_amount} | Net Variance: {run.net_variance_amount}",
        f"Matches Recorded: {len(matches)}",
    ]
    for m in matches[:25]:
        lines.append(
            f"  Match {m.id}: status={m.match_status} matched={m.matched_amount} variance={m.variance_amount} rationale={m.matching_rationale}"
        )
    return SourceDocumentRecord(
        source_type="reconciliation_case",
        source_id=run.id,
        client_id=run.client_id,
        period_id=run.period_id,
        title=f"Reconciliation Run ({run.run_status}, variance {run.net_variance_amount} {run.currency})",
        raw_text="\n".join(lines),
        metadata={
            "reconciliation_run_id": str(run.id),
            "financial_account_id": str(run.financial_account_id),
            "run_status": run.run_status,
            "net_variance_amount": str(run.net_variance_amount),
            "currency": run.currency,
        },
        source_updated_at=run.updated_at,
    )


def _build_source_record_for_exception(
    session: Session, firm_id: uuid.UUID, exc: ExceptionRecord
) -> SourceDocumentRecord:
    investigations = list(
        session.execute(
            select(InvestigationRecord).where(
                InvestigationRecord.firm_id == firm_id,
                InvestigationRecord.exception_id == exc.id,
            )
        ).scalars()
    )
    comments = list(
        session.execute(
            select(Comment).where(
                Comment.firm_id == firm_id,
                Comment.target_type == "exception",
                Comment.target_id == exc.id,
            )
        ).scalars()
    )
    lines = [
        f"Financial Exception [{exc.exception_ref}]: {exc.title}",
        f"Classification: {exc.classification} | Severity: {exc.severity} | Materiality: {exc.materiality} | Status: {exc.status}",
        f"Impact Amount: {exc.impact_amount} {exc.currency}",
        f"Flagged Reason: {exc.flagged_reason}",
        f"Required Action: {exc.required_action}",
    ]
    for inv in investigations:
        if inv.ai_summary:
            lines.append(f"Advisory Summary ({inv.source_provenance}): {inv.ai_summary}")
        if inv.human_findings:
            lines.append(f"Human Findings: {inv.human_findings}")
    for c in comments:
        lines.append(f"Note: {c.body}")

    return SourceDocumentRecord(
        source_type="exception",
        source_id=exc.id,
        client_id=exc.client_id,
        period_id=exc.period_id,
        title=f"Exception {exc.exception_ref}: {exc.title}",
        raw_text="\n".join(lines),
        metadata={
            "exception_id": str(exc.id),
            "exception_ref": exc.exception_ref,
            "classification": exc.classification,
            "severity": exc.severity,
            "status": exc.status,
            "impact_amount": str(exc.impact_amount),
            "currency": exc.currency,
        },
        source_updated_at=exc.updated_at,
    )


def _build_source_record_for_close_period(
    session: Session, firm_id: uuid.UUID, period: AccountingPeriod
) -> SourceDocumentRecord:
    checklist = list(
        session.execute(
            select(CloseChecklistItem).where(
                CloseChecklistItem.firm_id == firm_id,
                CloseChecklistItem.period_id == period.id,
            )
        ).scalars()
    )
    lines = [
        f"Financial Close Record [{period.period_code}]: {period.period_name}",
        f"Date Range: {period.start_date} to {period.end_date}",
        f"Close Status: {period.close_status} | Progress: {period.close_progress_pct}%",
    ]
    if period.reopened_reason:
        lines.append(f"Reopened Reason: {period.reopened_reason}")
    for item in checklist:
        lines.append(
            f"  Checklist [{item.category}] {item.title}: status={item.status} blocker={item.is_blocker}"
        )
    return SourceDocumentRecord(
        source_type="close_record",
        source_id=period.id,
        client_id=period.client_id,
        period_id=period.id,
        title=f"Close Period {period.period_code}: {period.period_name} ({period.close_status})",
        raw_text="\n".join(lines),
        metadata={
            "period_id": str(period.id),
            "period_code": period.period_code,
            "close_status": period.close_status,
            "close_progress_pct": str(period.close_progress_pct),
        },
        source_updated_at=period.updated_at,
    )


def _build_source_record_for_audit_event(
    event: AuditEvent,
) -> SourceDocumentRecord | None:
    if event.entity_type not in _RELEVANT_AUDIT_ENTITIES:
        return None
    redacted_new = redact_sensitive_data(event.new_state_ref or {})
    redacted_prev = redact_sensitive_data(event.previous_state_ref or {})
    client_id: uuid.UUID | None = None
    period_id: uuid.UUID | None = None
    if isinstance(redacted_new, dict):
        raw_cid = redacted_new.get("client_id")
        raw_pid = redacted_new.get("period_id")
        try:
            if raw_cid:
                client_id = uuid.UUID(str(raw_cid))
            if raw_pid:
                period_id = uuid.UUID(str(raw_pid))
        except ValueError:
            pass
    text = (
        f"Audit Event [{event.action}] on {event.entity_type} {event.entity_id}\n"
        f"Actor Role: {event.actor_role} | Occurred At: {event.occurred_at.isoformat()}\n"
        f"Previous State: {_format_json_summary(redacted_prev)}\n"
        f"New State: {_format_json_summary(redacted_new)}"
    )
    return SourceDocumentRecord(
        source_type="audit_event",
        source_id=event.id,
        client_id=client_id,
        period_id=period_id,
        title=f"Audit: {event.action} ({event.entity_type})",
        raw_text=text,
        sensitivity_level="restricted",
        allowed_roles=("firm_admin", "partner_approver", "senior_accountant", "read_only_auditor"),
        metadata={
            "audit_event_id": str(event.id),
            "action": event.action,
            "entity_type": event.entity_type,
            "entity_id": str(event.entity_id),
            "occurred_at": event.occurred_at.isoformat(),
        },
        source_updated_at=event.occurred_at,
    )


class RagIngestionService:
    """Indexes and synchronizes tenant financial knowledge sources, accounting policies, and ABAC grants."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        settings: AppSettings,
        embedding_provider: EmbeddingProvider,
        observability: ObservabilityRegistry | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._embedder = embedding_provider
        self._observability = observability

    def create_accounting_policy(
        self,
        ctx: AuthContext,
        *,
        client_id: uuid.UUID | None,
        policy_code: str,
        title: str,
        category: str,
        content_text: str,
        effective_from: date | None = None,
        effective_to: date | None = None,
        version: int = 1,
        status: str = "active",
        sensitivity_level: str = "standard",
        allowed_roles: list[str] | None = None,
        auto_index: bool = True,
    ) -> AccountingPolicy:
        AuthorizationService.authorize_any(
            ctx, required_permissions=("users:manage", "close:signoff", "retention:manage")
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            if client_id is not None:
                client = ClientRepository(ts, firm_id).get_by_id(client_id)
                if client is None:
                    raise NotFoundError("Client was not found")
            if effective_from and effective_to and effective_to < effective_from:
                raise ValidationError("effective_to cannot precede effective_from")

            repo = AccountingPolicyRepository(ts, firm_id)
            existing = [
                p
                for p in repo.list_policies(client_id=client_id)
                if p.policy_code == policy_code.strip() and p.version == version
            ]
            if existing:
                raise ConflictError(
                    f"Policy '{policy_code}' version {version} already exists for this firm"
                )
            policy = repo.create_policy(
                client_id=client_id,
                policy_code=policy_code,
                title=title,
                category=category,
                content_text=content_text,
                effective_from=effective_from,
                effective_to=effective_to,
                version=version,
                status=status,
                sensitivity_level=sensitivity_level,
                allowed_roles=allowed_roles or [],
                created_by_membership_id=ctx.active_membership_id,
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="accounting_policy.created",
                entity_type="accounting_policy",
                entity_id=policy.id,
                new_state_ref={
                    "policy_code": policy.policy_code,
                    "version": policy.version,
                    "category": policy.category,
                    "status": policy.status,
                    "sensitivity_level": policy.sensitivity_level,
                    "client_id": str(policy.client_id) if policy.client_id else None,
                },
            )
            if auto_index:
                rec = _build_source_record_for_policy(policy)
                if rec is not None:
                    self._index_records_in_session(ts, firm_id, [rec], force=True)
            return policy

    def list_accounting_policies(
        self,
        ctx: AuthContext,
        *,
        client_id: uuid.UUID | None = None,
        status: str | None = None,
    ) -> list[AccountingPolicy]:
        AuthorizationService.authorize_any(
            ctx, required_permissions=("reconciliation:read", "documents:read")
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            return AccountingPolicyRepository(ts, firm_id).list_policies(
                client_id=client_id, status=status
            )

    def upsert_client_access_grant(
        self,
        ctx: AuthContext,
        *,
        membership_id: uuid.UUID,
        client_id: uuid.UUID,
        access_level: str = "read",
    ) -> ClientAccessGrant:
        AuthorizationService.authorize(ctx, required_permission="users:manage")
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            member = ts.execute(
                select(FirmMembership).where(
                    FirmMembership.firm_id == firm_id,
                    FirmMembership.id == membership_id,
                    FirmMembership.status == "active",
                )
            ).scalar_one_or_none()
            if member is None:
                raise NotFoundError("Active firm membership was not found")
            client = ClientRepository(ts, firm_id).get_by_id(client_id)
            if client is None:
                raise NotFoundError("Client was not found")
            grant = ClientAccessGrantRepository(ts, firm_id).upsert_grant(
                membership_id=membership_id,
                client_id=client_id,
                access_level=access_level,
                granted_by_membership_id=ctx.active_membership_id,
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="abac.client_grant.upserted",
                entity_type="client_access_grant",
                entity_id=grant.id,
                new_state_ref={
                    "membership_id": str(membership_id),
                    "client_id": str(client_id),
                    "access_level": access_level,
                },
            )
            return grant

    def revoke_client_access_grant(
        self,
        ctx: AuthContext,
        *,
        membership_id: uuid.UUID,
        client_id: uuid.UUID,
    ) -> bool:
        AuthorizationService.authorize(ctx, required_permission="users:manage")
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            removed = ClientAccessGrantRepository(ts, firm_id).revoke_grant(
                membership_id=membership_id, client_id=client_id
            )
            if removed:
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="abac.client_grant.revoked",
                    entity_type="client",
                    entity_id=client_id,
                    new_state_ref={"membership_id": str(membership_id), "client_id": str(client_id)},
                )
            return removed

    def list_client_access_grants(
        self,
        ctx: AuthContext,
        *,
        membership_id: uuid.UUID | None = None,
        client_id: uuid.UUID | None = None,
    ) -> list[ClientAccessGrant]:
        AuthorizationService.authorize(ctx, required_permission="users:manage")
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            return ClientAccessGrantRepository(ts, firm_id).list_grants(
                membership_id=membership_id, client_id=client_id
            )

    def _index_records_in_session(
        self,
        session: Session,
        firm_id: uuid.UUID,
        records: list[SourceDocumentRecord],
        *,
        force: bool = False,
    ) -> tuple[int, int, int]:
        """Upsert RagDocument rows and embed/store RagChunk rows in the active tenant transaction."""
        if not records:
            return 0, 0, 0

        assert_external_provider_authorized(
            session,
            firm_id=firm_id,
            settings=self._settings,
            provider=self._embedder,
        )

        doc_repo = RagDocumentRepository(session, firm_id)
        chunk_repo = RagChunkRepository(session, firm_id)

        pending_embed: list[tuple[RagDocument, list[Any]]] = []
        skipped = 0

        for rec in records:
            norm_text = normalize_financial_text(rec.raw_text)
            if not norm_text:
                continue
            content_hash = sha256_text(norm_text)
            rag_doc, changed = doc_repo.upsert_document(
                client_id=rec.client_id,
                period_id=rec.period_id,
                source_type=rec.source_type,
                source_id=rec.source_id,
                title=rec.title,
                normalized_text=norm_text,
                content_hash=content_hash,
                sensitivity_level=rec.sensitivity_level,
                allowed_roles=list(rec.allowed_roles),
                allowed_membership_ids=list(rec.allowed_membership_ids),
                metadata_json=rec.metadata,
                source_updated_at=rec.source_updated_at,
            )
            has_chunks = chunk_repo.count_chunks_for_document(rag_doc.id) > 0
            if not force and not changed and has_chunks:
                skipped += 1
                continue

            base_meta = dict(rec.metadata or {})
            base_meta.update(
                {
                    "source_type": rec.source_type,
                    "source_id": str(rec.source_id),
                    "title": rec.title,
                    "sensitivity_level": rec.sensitivity_level,
                }
            )
            chunks = chunk_text_with_provenance(
                norm_text,
                chunk_size_chars=self._settings.rag_chunk_size_chars,
                overlap_chars=self._settings.rag_chunk_overlap_chars,
                base_metadata=base_meta,
            )
            if chunks:
                pending_embed.append((rag_doc, chunks))

        if not pending_embed:
            return 0, skipped, 0

        flat_texts = [
            chunk.content_text for _, chunks in pending_embed for chunk in chunks
        ]
        emb_result = self._embedder.embed_texts(
            flat_texts, timeout_seconds=self._settings.ai_request_timeout_seconds
        )
        if self._observability is not None and emb_result.usage.total_tokens > 0:
            self._observability.record_ai_usage(
                prompt_tokens=emb_result.usage.prompt_tokens,
                completion_tokens=0,
                estimated_cost_usd=emb_result.usage.estimated_cost_usd,
                success=True,
            )

        offset = 0
        indexed_docs = 0
        total_chunks = 0
        for rag_doc, chunks in pending_embed:
            count = len(chunks)
            chunk_rows = []
            for idx, chunk in enumerate(chunks):
                vec = emb_result.embeddings[offset + idx]
                chunk_rows.append(
                    {
                        "chunk_index": chunk.chunk_index,
                        "content_text": chunk.content_text,
                        "content_hash": chunk.content_hash,
                        "token_count": chunk.token_count,
                        "metadata_json": chunk.metadata,
                        "embedding_provider": emb_result.provider_name,
                        "embedding_model": emb_result.model_name,
                        "embedding_dim": emb_result.dimensions,
                        "embedding_vector": vec,
                    }
                )
            chunk_repo.replace_chunks(rag_document=rag_doc, chunks=chunk_rows)
            offset += count
            indexed_docs += 1
            total_chunks += count

        return indexed_docs, skipped, total_chunks

    def update_document_access_policy(
        self,
        ctx: AuthContext,
        *,
        source_type: str,
        source_id: uuid.UUID,
        sensitivity_level: str,
        allowed_roles: list[str],
        allowed_membership_ids: list[uuid.UUID],
    ) -> RagDocument:
        AuthorizationService.authorize(ctx, required_permission="users:manage")
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            repo = RagDocumentRepository(ts, firm_id)
            doc = repo.get_by_source(
                source_type=source_type, source_id=source_id, for_update=True
            )
            if doc is None or doc.deleted_at is not None:
                raise NotFoundError("Indexed RAG document was not found")
            doc.sensitivity_level = sensitivity_level
            doc.allowed_roles = sorted(set(allowed_roles))
            doc.allowed_membership_ids = sorted({str(m) for m in allowed_membership_ids})
            ts.flush()
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="rag.document_abac.updated",
                entity_type="rag_document",
                entity_id=doc.id,
                new_state_ref={
                    "source_type": source_type,
                    "source_id": str(source_id),
                    "sensitivity_level": sensitivity_level,
                    "allowed_roles": doc.allowed_roles,
                    "allowed_membership_count": len(doc.allowed_membership_ids),
                },
            )
            return doc

    def delete_source_from_index(
        self,
        ctx: AuthContext,
        *,
        source_type: str,
        source_id: uuid.UUID,
    ) -> bool:
        AuthorizationService.authorize_any(
            ctx, required_permissions=("documents:upload", "users:manage", "retention:manage")
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            removed = RagDocumentRepository(ts, firm_id).soft_delete_source(
                source_type=source_type, source_id=source_id
            )
            if removed:
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="rag.source.deleted",
                    entity_type=source_type,
                    entity_id=source_id,
                    new_state_ref={"sync_status": "deleted"},
                )
            return removed

    def sync_firm_sources(
        self,
        ctx: AuthContext,
        *,
        source_types: list[str] | None = None,
        client_id: uuid.UUID | None = None,
        force: bool = False,
    ) -> RagSyncSummary:
        AuthorizationService.authorize_any(
            ctx,
            required_permissions=(
                "documents:upload",
                "reconciliation:run",
                "exceptions:investigate",
                "users:manage",
            ),
        )
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None
        selected_types = list(source_types) if source_types else list(ALL_RAG_SOURCE_TYPES)
        for st in selected_types:
            if st not in ALL_RAG_SOURCE_TYPES:
                raise ValidationError(f"Unsupported RAG source_type '{st}'")

        with tenant_session(self._session_factory, firm_id) as ts:
            if client_id is not None:
                if ClientRepository(ts, firm_id).get_by_id(client_id) is None:
                    raise NotFoundError("Client was not found")

            records: list[SourceDocumentRecord] = []
            deleted_count = 0
            doc_repo = RagDocumentRepository(ts, firm_id)

            if "document" in selected_types:
                stmt = select(Document).where(Document.firm_id == firm_id)
                if client_id is not None:
                    stmt = stmt.where(Document.client_id == client_id)
                for doc in ts.execute(stmt).scalars():
                    rec = _build_source_record_for_document(ts, firm_id, doc)
                    if rec is not None:
                        records.append(rec)
                    elif doc.deleted_at is not None:
                        if doc_repo.soft_delete_source(
                            source_type="document", source_id=doc.id
                        ):
                            deleted_count += 1

            if "invoice" in selected_types:
                stmt = select(ExtractionRun).where(ExtractionRun.firm_id == firm_id)
                for run in ts.execute(stmt).scalars():
                    rec = _build_source_record_for_invoice_run(ts, firm_id, run)
                    if rec is not None and (client_id is None or rec.client_id == client_id):
                        records.append(rec)
                    elif run.status == "rejected":
                        if doc_repo.soft_delete_source(
                            source_type="invoice", source_id=run.id
                        ):
                            deleted_count += 1

            if "vendor_customer" in selected_types:
                records.extend(
                    _build_vendor_customer_records(ts, firm_id, client_id=client_id)
                )

            if "accounting_policy" in selected_types:
                stmt = select(AccountingPolicy).where(AccountingPolicy.firm_id == firm_id)
                if client_id is not None:
                    stmt = stmt.where(
                        (AccountingPolicy.client_id == client_id)
                        | AccountingPolicy.client_id.is_(None)
                    )
                for pol in ts.execute(stmt).scalars():
                    rec = _build_source_record_for_policy(pol)
                    if rec is not None:
                        records.append(rec)
                    elif doc_repo.soft_delete_source(
                        source_type="accounting_policy", source_id=pol.id
                    ):
                        deleted_count += 1

            if "reconciliation_case" in selected_types:
                stmt = select(ReconciliationRun).where(ReconciliationRun.firm_id == firm_id)
                if client_id is not None:
                    stmt = stmt.where(ReconciliationRun.client_id == client_id)
                for run in ts.execute(stmt).scalars():
                    records.append(_build_source_record_for_reconciliation(ts, firm_id, run))

            if "exception" in selected_types:
                stmt = select(ExceptionRecord).where(ExceptionRecord.firm_id == firm_id)
                if client_id is not None:
                    stmt = stmt.where(ExceptionRecord.client_id == client_id)
                for exc in ts.execute(stmt).scalars():
                    records.append(_build_source_record_for_exception(ts, firm_id, exc))

            if "close_record" in selected_types:
                stmt = select(AccountingPeriod).where(AccountingPeriod.firm_id == firm_id)
                if client_id is not None:
                    stmt = stmt.where(AccountingPeriod.client_id == client_id)
                for period in ts.execute(stmt).scalars():
                    records.append(_build_source_record_for_close_period(ts, firm_id, period))

            if "audit_event" in selected_types:
                stmt = (
                    select(AuditEvent)
                    .where(AuditEvent.firm_id == firm_id)
                    .order_by(AuditEvent.occurred_at.desc())
                    .limit(200)
                )
                for ev in ts.execute(stmt).scalars():
                    rec = _build_source_record_for_audit_event(ev)
                    if rec is not None and (client_id is None or rec.client_id == client_id):
                        records.append(rec)

            indexed_count, skipped_count, chunk_count = self._index_records_in_session(
                ts, firm_id, records, force=force
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "member",
                action="rag.index.synced",
                entity_type="firm",
                entity_id=firm_id,
                new_state_ref={
                    "source_types": selected_types,
                    "client_id": str(client_id) if client_id else None,
                    "indexed_count": indexed_count,
                    "skipped_unchanged_count": skipped_count,
                    "deleted_count": deleted_count,
                    "chunk_count": chunk_count,
                },
            )
            return RagSyncSummary(
                indexed_count=indexed_count,
                skipped_unchanged_count=skipped_count,
                deleted_count=deleted_count,
                chunk_count=chunk_count,
                source_types_synced=selected_types,
            )
