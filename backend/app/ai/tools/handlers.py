"""Governed Phase 2 tool handlers delegating exclusively to authorized domain services and repositories."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from app.ai.reconciliation_assistant import generate_reconciliation_candidates
from app.core.config import AppSettings
from app.core.currencies import group_amounts_by_currency
from app.core.exceptions import AuthorizationError, NotFoundError, ValidationError
from app.db.models.accounting import LedgerEntry, Transaction
from app.db.models.ai import ExtractionRun
from app.db.models.governance import SystemConfiguration
from app.db.models.operations import Document
from app.db.models.rag import ClientAccessGrant
from app.db.session import tenant_session
from app.repositories.ai import ExtractionRepository
from app.repositories.clients import ClientRepository
from app.repositories.exceptions import ExceptionRepository
from app.repositories.idempotency import canonical_request_hash
from app.repositories.periods import PeriodRepository
from app.repositories.rag import ClientAccessGrantRepository
from app.repositories.reconciliations import ReconciliationRepository
from app.repositories.tools import ToolApprovalRepository
from app.schemas.ai import ExceptionIntelligenceRequest
from app.schemas.exceptions import ExceptionNoteRequest, ExceptionTransitionRequest
from app.schemas.reconciliations import ReconciliationRunCreateRequest
from app.security.audit import AuditService
from app.services.ai_document_service import AiDocumentService
from app.services.ai_intelligence_service import AiIntelligenceService
from app.services.auth_service import AuthContext
from app.services.client_service import ClientService
from app.services.document_service import DocumentService
from app.services.exception_service import ExceptionService
from app.services.period_service import PeriodService
from app.services.rag_retrieval_service import ABAC_STRICT_CONFIG_KEY, RagRetrievalService
from app.services.reconciliation_service import ReconciliationService
from app.services.transaction_service import TransactionService

from .registry import ToolDefinition, ToolExecutionContext, ToolRegistry
from .schemas import (
    CreateExceptionInvestigationInput,
    CreateExceptionInvestigationOutput,
    ExecuteReconciliationInput,
    ExecuteReconciliationOutput,
    ExtractDocumentInformationInput,
    ExtractDocumentInformationOutput,
    GenerateResolutionRecommendationsInput,
    GenerateResolutionRecommendationsOutput,
    GetClientFinancialSummaryInput,
    GetClientFinancialSummaryOutput,
    GetDiscrepancyDetailsInput,
    GetDiscrepancyDetailsOutput,
    GetDocumentMetadataInput,
    GetDocumentMetadataOutput,
    GetExceptionHistoryInput,
    GetExceptionHistoryOutput,
    GetHistoricalReconciliationRecordsInput,
    GetHistoricalReconciliationRecordsOutput,
    GetInvoiceDetailsInput,
    GetInvoiceDetailsOutput,
    GetReconciliationResultsInput,
    GetReconciliationResultsOutput,
    GetTransactionRecordsInput,
    GetTransactionRecordsOutput,
    GetVendorInformationInput,
    GetVendorInformationOutput,
    IdentifyUnmatchedTransactionsInput,
    IdentifyUnmatchedTransactionsOutput,
    RecordWorkflowExecutionResultsInput,
    RecordWorkflowExecutionResultsOutput,
    RequestHumanApprovalInput,
    RequestHumanApprovalOutput,
    RetrieveFinancialKnowledgeInput,
    RetrieveFinancialKnowledgeOutput,
    SubmitApprovedActionInput,
    SubmitApprovedActionOutput,
    UpdateInvestigationStatusInput,
    UpdateInvestigationStatusOutput,
    ValidateExtractedFinancialFieldsInput,
    ValidateExtractedFinancialFieldsOutput,
)


def assert_client_abac_access(
    session: Any,
    *,
    ctx: AuthContext,
    firm_id: uuid.UUID,
    client_id: uuid.UUID | None,
    settings: AppSettings,
    require_write: bool = False,
) -> None:
    """Enforce Phase 1 ABAC client_access_grants consistently across all Phase 2 tools."""
    if client_id is None:
        return
    if ctx.active_role_code in ("firm_admin", "partner_approver"):
        return
    assert ctx.active_membership_id is not None

    strict = settings.rag_abac_strict_client_grants
    if not strict:
        cfg = session.execute(
            select(SystemConfiguration).where(
                SystemConfiguration.firm_id == firm_id,
                SystemConfiguration.config_key == ABAC_STRICT_CONFIG_KEY,
            )
        ).scalar_one_or_none()
        if cfg is not None and isinstance(cfg.config_value, dict):
            strict = bool(cfg.config_value.get("strict"))

    has_grants = ClientAccessGrantRepository(session, firm_id).has_grants_for_membership(
        ctx.active_membership_id
    )
    if not strict and not has_grants:
        return

    grant = session.execute(
        select(ClientAccessGrant).where(
            ClientAccessGrant.firm_id == firm_id,
            ClientAccessGrant.membership_id == ctx.active_membership_id,
            ClientAccessGrant.client_id == client_id,
        )
    ).scalar_one_or_none()
    if grant is None:
        raise AuthorizationError(
            "ABAC policy denies access to the requested client's financial records"
        )
    if require_write and grant.access_level == "read":
        raise AuthorizationError(
            "ABAC policy grants read-only access for this client; write action denied"
        )


def _check_client_abac(
    tctx: ToolExecutionContext,
    client_id: uuid.UUID | None,
    *,
    require_write: bool = False,
) -> None:
    firm_id = tctx.auth.active_firm_id
    assert firm_id is not None
    with tenant_session(tctx.session_factory, firm_id) as ts:
        assert_client_abac_access(
            ts,
            ctx=tctx.auth,
            firm_id=firm_id,
            client_id=client_id,
            settings=tctx.settings,
            require_write=require_write,
        )


# ---------------------------------------------------------------------------
# 1. Financial Data Handlers
# ---------------------------------------------------------------------------
def _handle_get_invoice_details(
    tctx: ToolExecutionContext, inp: GetInvoiceDetailsInput
) -> GetInvoiceDetailsOutput:
    firm_id = tctx.auth.active_firm_id
    assert firm_id is not None
    if not any([inp.extraction_run_id, inp.document_id, inp.invoice_number]):
        raise ValidationError(
            "Provide at least one of extraction_run_id, document_id, or invoice_number"
        )

    with tenant_session(tctx.session_factory, firm_id) as ts:
        ext_repo = ExtractionRepository(ts, firm_id)
        run: ExtractionRun | None = None
        if inp.extraction_run_id is not None:
            run = ext_repo.get_run_by_id(inp.extraction_run_id)
        elif inp.document_id is not None:
            runs = ext_repo.list_runs_for_document(inp.document_id)
            run = runs[0] if runs else None
        elif inp.invoice_number is not None:
            run = ts.execute(
                select(ExtractionRun)
                .where(
                    ExtractionRun.firm_id == firm_id,
                    ExtractionRun.effective_payload["invoice_number"].astext
                    == inp.invoice_number.strip(),
                )
                .order_by(ExtractionRun.created_at.desc())
            ).scalars().first()
        if run is None:
            raise NotFoundError("Invoice extraction run was not found")

        doc = ts.execute(
            select(Document).where(
                Document.firm_id == firm_id,
                Document.id == run.document_id,
                Document.deleted_at.is_(None),
            )
        ).scalar_one_or_none()
        if doc is None:
            raise NotFoundError("Backing document for invoice was not found")
        assert_client_abac_access(
            ts,
            ctx=tctx.auth,
            firm_id=firm_id,
            client_id=doc.client_id,
            settings=tctx.settings,
        )
        corrs = ext_repo.list_corrections(run.id)
        return GetInvoiceDetailsOutput(
            extraction_run_id=run.id,
            document_id=doc.id,
            client_id=doc.client_id,
            document_category=run.document_category,
            status=run.status,
            validation_passed=run.validation_passed,
            effective_payload=dict(run.effective_payload or {}),
            validation_summary=dict(run.validation_summary or {}),
            correction_count=len(corrs),
        )


def _handle_get_vendor_information(
    tctx: ToolExecutionContext, inp: GetVendorInformationInput
) -> GetVendorInformationOutput:
    firm_id = tctx.auth.active_firm_id
    assert firm_id is not None
    with tenant_session(tctx.session_factory, firm_id) as ts:
        if ClientRepository(ts, firm_id).get_by_id(inp.client_id) is None:
            raise NotFoundError("Client was not found")
        assert_client_abac_access(
            ts,
            ctx=tctx.auth,
            firm_id=firm_id,
            client_id=inp.client_id,
            settings=tctx.settings,
        )
        needle = inp.vendor_name.strip().lower()
        all_txs = [
            tx
            for tx in ts.execute(
                select(Transaction)
                .where(Transaction.firm_id == firm_id, Transaction.client_id == inp.client_id)
                .order_by(Transaction.transaction_date.desc())
            ).scalars()
            if tx.counterparty_name and needle in tx.counterparty_name.lower()
        ]
        # FX-AUD-012: Aggregate ALL matching vendor transactions before slicing sample IDs/references
        grouped_totals = group_amounts_by_currency(
            [(t.currency, t.amount) for t in all_txs]
        )
        currencies = list(grouped_totals.keys())
        totals_by_currency = {cur: str(amt) for cur, amt in grouped_totals.items()}
        agg_str: str | None = (
            totals_by_currency[currencies[0]]
            if len(currencies) == 1
            else ("0.0000" if len(currencies) == 0 else None)
        )
        latest_dt = max((t.transaction_date for t in all_txs), default=None)
        txs = all_txs[: inp.limit]

        doc_ids = {
            d.id
            for d in ts.execute(
                select(Document).where(
                    Document.firm_id == firm_id,
                    Document.client_id == inp.client_id,
                    Document.deleted_at.is_(None),
                )
            ).scalars()
        }
        run_ids: list[uuid.UUID] = []
        if doc_ids:
            for run in ts.execute(
                select(ExtractionRun).where(
                    ExtractionRun.firm_id == firm_id,
                    ExtractionRun.document_id.in_(doc_ids),
                )
            ).scalars():
                cp = str((run.effective_payload or {}).get("counterparty_name") or "").lower()
                if needle in cp:
                    run_ids.append(run.id)

        return GetVendorInformationOutput(
            client_id=inp.client_id,
            vendor_name=inp.vendor_name.strip(),
            transaction_count=len(all_txs),
            currencies=currencies,
            totals_by_currency=totals_by_currency,
            aggregate_amount=agg_str,
            latest_transaction_date=latest_dt,
            transaction_ids=[t.id for t in txs],
            sample_references=[t.external_transaction_ref for t in txs[:10]],
            invoice_run_ids=run_ids[:20],
        )


def _handle_get_transaction_records(
    tctx: ToolExecutionContext, inp: GetTransactionRecordsInput
) -> GetTransactionRecordsOutput:
    _check_client_abac(tctx, inp.client_id)
    svc = TransactionService(session_factory=tctx.session_factory)
    items, _ = svc.list_transactions(
        tctx.auth,
        offset=0,
        limit=inp.limit,
        client_id=inp.client_id,
        period_id=inp.period_id,
        financial_account_id=inp.financial_account_id,
        status=inp.status,
    )
    return GetTransactionRecordsOutput(
        total_returned=len(items),
        transactions=[item.model_dump(mode="json") for item in items],
    )


def _handle_get_client_financial_summary(
    tctx: ToolExecutionContext, inp: GetClientFinancialSummaryInput
) -> GetClientFinancialSummaryOutput:
    _check_client_abac(tctx, inp.client_id)
    client_svc = ClientService(session_factory=tctx.session_factory)
    period_svc = PeriodService(session_factory=tctx.session_factory)
    exc_svc = ExceptionService(session_factory=tctx.session_factory)

    client = client_svc.get_client(tctx.auth, client_id=inp.client_id)
    op_status = client_svc.get_operational_status(tctx.auth, client_id=inp.client_id)
    periods, _ = period_svc.list_periods(
        tctx.auth, offset=0, limit=10, client_id=inp.client_id
    )
    exceptions, _ = exc_svc.list_exceptions(
        tctx.auth, offset=0, limit=100, client_id=inp.client_id
    )
    open_excs = [e for e in exceptions if e.status not in ("resolved", "dismissed")]
    impact_grouped = group_amounts_by_currency(
        [(e.currency, e.impact_amount) for e in open_excs]
    )
    impact_by_currency = {cur: str(amt) for cur, amt in impact_grouped.items()}
    single_total_impact: str | None = (
        impact_by_currency[next(iter(impact_by_currency))]
        if len(impact_by_currency) == 1
        else ("0.0000" if len(impact_by_currency) == 0 else None)
    )

    return GetClientFinancialSummaryOutput(
        client_id=client.id,
        client_code=client.client_code,
        legal_name=client.legal_name,
        functional_currency=client.functional_currency,
        status=client.status,
        operational_counts={
            "active_periods": op_status.active_periods_count,
            "closed_periods": op_status.closed_periods_count,
            "open_exceptions": op_status.open_exceptions_count,
            "transactions": op_status.transactions_count,
        },
        open_exceptions_count=len(open_excs),
        open_exception_impact_by_currency=impact_by_currency,
        total_open_exception_impact=single_total_impact,
        latest_periods=[p.model_dump(mode="json") for p in periods],
    )


def _handle_get_historical_reconciliation_records(
    tctx: ToolExecutionContext, inp: GetHistoricalReconciliationRecordsInput
) -> GetHistoricalReconciliationRecordsOutput:
    _check_client_abac(tctx, inp.client_id)
    svc = ReconciliationService(session_factory=tctx.session_factory)
    runs, _ = svc.list_runs(
        tctx.auth,
        offset=0,
        limit=inp.limit,
        client_id=inp.client_id,
        period_id=inp.period_id,
    )
    return GetHistoricalReconciliationRecordsOutput(
        runs=[r.model_dump(mode="json") for r in runs]
    )


# ---------------------------------------------------------------------------
# 2. Reconciliation Handlers
# ---------------------------------------------------------------------------
def _handle_execute_reconciliation(
    tctx: ToolExecutionContext, inp: ExecuteReconciliationInput
) -> ExecuteReconciliationOutput:
    _check_client_abac(tctx, inp.client_id, require_write=True)
    svc = ReconciliationService(session_factory=tctx.session_factory)
    req = ReconciliationRunCreateRequest(
        client_id=inp.client_id,
        period_id=inp.period_id,
        financial_account_id=inp.financial_account_id,
        idempotency_key=inp.run_idempotency_key,
        currency=inp.currency,
        total_source_amount=inp.total_source_amount,
        total_ledger_amount=inp.total_ledger_amount,
    )
    run, created = svc.create_run(tctx.auth, req)
    return ExecuteReconciliationOutput(
        reconciliation_run_id=run.id,
        run_status=run.run_status,
        net_variance_amount=str(run.net_variance_amount),
        currency=run.currency,
        idempotent_replay=not created,
    )


def _handle_get_reconciliation_results(
    tctx: ToolExecutionContext, inp: GetReconciliationResultsInput
) -> GetReconciliationResultsOutput:
    svc = ReconciliationService(session_factory=tctx.session_factory)
    run = svc.get_run(tctx.auth, run_id=inp.reconciliation_run_id)
    _check_client_abac(tctx, run.client_id)
    matches = svc.list_matches(tctx.auth, run_id=run.id)
    return GetReconciliationResultsOutput(
        run=run.model_dump(mode="json"),
        matches=[m.model_dump(mode="json") for m in matches],
    )


def _handle_identify_unmatched_transactions(
    tctx: ToolExecutionContext, inp: IdentifyUnmatchedTransactionsInput
) -> IdentifyUnmatchedTransactionsOutput:
    firm_id = tctx.auth.active_firm_id
    assert firm_id is not None
    with tenant_session(tctx.session_factory, firm_id) as ts:
        if ClientRepository(ts, firm_id).get_by_id(inp.client_id) is None:
            raise NotFoundError("Client was not found")
        period = PeriodRepository(ts, firm_id).get_by_id(inp.period_id)
        if period is None or period.client_id != inp.client_id:
            raise ValidationError("period_id must belong to the specified client")
        assert_client_abac_access(
            ts,
            ctx=tctx.auth,
            firm_id=firm_id,
            client_id=inp.client_id,
            settings=tctx.settings,
        )
        txs = list(
            ts.execute(
                select(Transaction).where(
                    Transaction.firm_id == firm_id,
                    Transaction.client_id == inp.client_id,
                    Transaction.period_id == inp.period_id,
                    Transaction.status.in_(("imported", "posted")),
                )
            ).scalars()
        )
        entries = list(
            ts.execute(
                select(LedgerEntry).where(
                    LedgerEntry.firm_id == firm_id,
                    LedgerEntry.client_id == inp.client_id,
                    LedgerEntry.period_id == inp.period_id,
                )
            ).scalars()
        )
        suggestions, unmatched = generate_reconciliation_candidates(
            transactions=txs,
            ledger_entries=entries,
            fuzzy_enabled=tctx.settings.ai_reconciliation_fuzzy_enabled,
            fuzzy_threshold=tctx.settings.ai_reconciliation_fuzzy_threshold,
            max_date_lag_days=inp.max_date_lag_days,
        )
        return IdentifyUnmatchedTransactionsOutput(
            client_id=inp.client_id,
            period_id=inp.period_id,
            unmatched_transaction_ids=unmatched,
            candidate_suggestions=[
                {
                    "source_transaction_id": str(s.source_transaction_id),
                    "ledger_entry_id": str(s.ledger_entry_id),
                    "match_kind": s.match_kind,
                    "total_score": s.total_score,
                    "score_components": s.score_components,
                    "rationale": s.rationale,
                }
                for s in suggestions
            ],
        )


def _handle_get_discrepancy_details(
    tctx: ToolExecutionContext, inp: GetDiscrepancyDetailsInput
) -> GetDiscrepancyDetailsOutput:
    if inp.reconciliation_run_id is None and inp.exception_id is None:
        raise ValidationError(
            "Provide either reconciliation_run_id or exception_id"
        )
    recon_svc = ReconciliationService(session_factory=tctx.session_factory)
    exc_svc = ExceptionService(session_factory=tctx.session_factory)

    run_dict: dict[str, Any] | None = None
    disc_matches: list[dict[str, Any]] = []
    linked_excs: list[dict[str, Any]] = []
    client_id: uuid.UUID | None = None
    period_id: uuid.UUID | None = None

    if inp.reconciliation_run_id is not None:
        run = recon_svc.get_run(tctx.auth, run_id=inp.reconciliation_run_id)
        client_id = run.client_id
        period_id = run.period_id
        _check_client_abac(tctx, client_id)
        run_dict = run.model_dump(mode="json")
        matches = recon_svc.list_matches(tctx.auth, run_id=run.id)
        disc_matches = [
            m.model_dump(mode="json")
            for m in matches
            if m.match_status != "matched" or m.variance_amount != Decimal("0.0000")
        ]

    if inp.exception_id is not None:
        exc = exc_svc.get_exception(tctx.auth, exception_id=inp.exception_id)
        _check_client_abac(tctx, exc.client_id)
        client_id = exc.client_id
        period_id = exc.period_id
        linked_excs.append(exc.model_dump(mode="json"))
    elif client_id is not None:
        excs, _ = exc_svc.list_exceptions(
            tctx.auth, offset=0, limit=50, client_id=client_id, period_id=period_id
        )
        linked_excs = [e.model_dump(mode="json") for e in excs]

    return GetDiscrepancyDetailsOutput(
        reconciliation_run=run_dict,
        discrepancy_matches=disc_matches,
        linked_exceptions=linked_excs,
    )


# ---------------------------------------------------------------------------
# 3. Document Intelligence Handlers
# ---------------------------------------------------------------------------
def _handle_extract_document_information(
    tctx: ToolExecutionContext, inp: ExtractDocumentInformationInput
) -> ExtractDocumentInformationOutput:
    doc_svc = DocumentService(session_factory=tctx.session_factory, settings=tctx.settings)
    doc = doc_svc.get_document(tctx.auth, document_id=inp.document_id)
    _check_client_abac(tctx, doc.client_id, require_write=True)

    ai_doc_svc = AiDocumentService(
        session_factory=tctx.session_factory,
        settings=tctx.settings,
        storage=tctx.storage_adapter,
        ocr_provider=tctx.ocr_provider,
        model_provider=tctx.model_provider,
        job_dispatcher=tctx.job_dispatcher,
        observability=tctx.observability,
        embedding_provider=tctx.embedding_provider,
    )
    res = ai_doc_svc.trigger_processing(
        tctx.auth,
        document_id=inp.document_id,
        execute_synchronously=inp.execute_synchronously,
    )
    return ExtractDocumentInformationOutput(
        document_id=inp.document_id,
        job_id=res.job.id,
        job_status=res.job.status,
        extraction_run_id=res.extraction_run_id,
        idempotent_replay=res.idempotent_replay,
    )


def _handle_validate_extracted_financial_fields(
    tctx: ToolExecutionContext, inp: ValidateExtractedFinancialFieldsInput
) -> ValidateExtractedFinancialFieldsOutput:
    ai_doc_svc = AiDocumentService(
        session_factory=tctx.session_factory,
        settings=tctx.settings,
        storage=tctx.storage_adapter,
        ocr_provider=tctx.ocr_provider,
        model_provider=tctx.model_provider,
        job_dispatcher=tctx.job_dispatcher,
        observability=tctx.observability,
        embedding_provider=tctx.embedding_provider,
    )
    run = ai_doc_svc.get_extraction_run(tctx.auth, run_id=inp.extraction_run_id)
    doc = DocumentService(
        session_factory=tctx.session_factory, settings=tctx.settings
    ).get_document(tctx.auth, document_id=run.document_id)
    _check_client_abac(tctx, doc.client_id)

    findings = list((run.validation_summary or {}).get("findings") or [])
    return ValidateExtractedFinancialFieldsOutput(
        extraction_run_id=run.id,
        document_id=run.document_id,
        validation_passed=run.validation_passed,
        status=run.status,
        ocr_confidence=str(run.ocr_confidence) if run.ocr_confidence is not None else None,
        extraction_confidence=(
            str(run.extraction_confidence)
            if run.extraction_confidence is not None
            else None
        ),
        findings=findings,
    )


def _handle_get_document_metadata(
    tctx: ToolExecutionContext, inp: GetDocumentMetadataInput
) -> GetDocumentMetadataOutput:
    doc_svc = DocumentService(session_factory=tctx.session_factory, settings=tctx.settings)
    doc = doc_svc.get_document(tctx.auth, document_id=inp.document_id)
    _check_client_abac(tctx, doc.client_id)

    ai_doc_svc = AiDocumentService(
        session_factory=tctx.session_factory,
        settings=tctx.settings,
        storage=tctx.storage_adapter,
        ocr_provider=tctx.ocr_provider,
        model_provider=tctx.model_provider,
        job_dispatcher=tctx.job_dispatcher,
        observability=tctx.observability,
        embedding_provider=tctx.embedding_provider,
    )
    latest_ocr_dict: dict[str, Any] | None = None
    try:
        ocr = ai_doc_svc.get_latest_ocr(tctx.auth, document_id=doc.id)
        latest_ocr_dict = {
            "id": str(ocr.id),
            "provider_name": ocr.provider_name,
            "status": ocr.status,
            "page_count": ocr.page_count,
            "average_confidence": str(ocr.average_confidence)
            if ocr.average_confidence is not None
            else None,
            "warnings": ocr.warnings,
        }
    except NotFoundError:
        latest_ocr_dict = None

    return GetDocumentMetadataOutput(
        document=doc.model_dump(mode="json"),
        latest_ocr=latest_ocr_dict,
    )


# ---------------------------------------------------------------------------
# 4. Exception Management Handlers
# ---------------------------------------------------------------------------
def _handle_create_exception_investigation(
    tctx: ToolExecutionContext, inp: CreateExceptionInvestigationInput
) -> CreateExceptionInvestigationOutput:
    _check_client_abac(tctx, inp.client_id, require_write=True)
    svc = AiIntelligenceService(
        session_factory=tctx.session_factory,
        settings=tctx.settings,
        ocr_provider=tctx.ocr_provider,
        model_provider=tctx.model_provider,
        observability=tctx.observability,
    )
    res = svc.analyze_exception_intelligence(
        tctx.auth,
        ExceptionIntelligenceRequest(
            client_id=inp.client_id,
            period_id=inp.period_id,
            exception_id=inp.exception_id,
        ),
    )
    if inp.notes and inp.exception_id is not None:
        ExceptionService(session_factory=tctx.session_factory).add_note(
            tctx.auth,
            exception_id=inp.exception_id,
            payload=ExceptionNoteRequest(body=inp.notes),
        )
    return CreateExceptionInvestigationOutput(
        analysis_id=res.id,
        advisory_only=res.advisory_only,
        untrusted_input_isolated=res.untrusted_input_isolated,
        deterministic_findings=res.deterministic_findings,
        ai_hypotheses=res.ai_hypotheses,
        evidence_refs=res.evidence_refs,
    )


def _handle_get_exception_history(
    tctx: ToolExecutionContext, inp: GetExceptionHistoryInput
) -> GetExceptionHistoryOutput:
    svc = ExceptionService(session_factory=tctx.session_factory)
    exc = svc.get_exception(tctx.auth, exception_id=inp.exception_id)
    _check_client_abac(tctx, exc.client_id)
    history = svc.get_activity_history(tctx.auth, exception_id=inp.exception_id)
    return GetExceptionHistoryOutput(
        exception=exc.model_dump(mode="json"),
        activity=[item.model_dump(mode="json") for item in history.items],
    )


def _handle_update_investigation_status(
    tctx: ToolExecutionContext, inp: UpdateInvestigationStatusInput
) -> UpdateInvestigationStatusOutput:
    svc = ExceptionService(session_factory=tctx.session_factory)
    exc = svc.get_exception(tctx.auth, exception_id=inp.exception_id)
    _check_client_abac(tctx, exc.client_id, require_write=True)
    updated = svc.transition_exception(
        tctx.auth,
        exception_id=inp.exception_id,
        payload=ExceptionTransitionRequest(
            target_status=inp.target_status,
            resolution_notes=inp.resolution_notes,
            version=inp.version,
        ),
    )
    return UpdateInvestigationStatusOutput(
        exception_id=updated.id,
        status=updated.status,
        version=updated.version,
        updated_at=updated.updated_at,
    )


def _handle_generate_resolution_recommendations(
    tctx: ToolExecutionContext, inp: GenerateResolutionRecommendationsInput
) -> GenerateResolutionRecommendationsOutput:
    exc_svc = ExceptionService(session_factory=tctx.session_factory)
    exc = exc_svc.get_exception(tctx.auth, exception_id=inp.exception_id)
    _check_client_abac(tctx, exc.client_id)

    verified_facts = [
        f"Exception {exc.exception_ref} ({exc.classification}, severity={exc.severity}, materiality={exc.materiality}): status={exc.status}, impact={exc.impact_amount} {exc.currency}",
        f"Flagged reason: {exc.flagged_reason}",
        f"Required action: {exc.required_action}",
    ]
    citations_out: list[dict[str, Any]] = []
    if inp.include_policy_citations:
        rag_svc = RagRetrievalService(
            session_factory=tctx.session_factory,
            settings=tctx.settings,
            embedding_provider=tctx.embedding_provider,
            model_provider=tctx.model_provider,
            observability=tctx.observability,
        )
        ret = rag_svc.retrieve(
            tctx.auth,
            query=f"{exc.title} {exc.flagged_reason} {exc.classification}",
            top_k=5,
            client_id=exc.client_id,
            period_id=exc.period_id,
            log_event=True,
        )
        citations_out = [
            {
                "citation_id": c.citation_id,
                "source_type": c.source_type,
                "source_id": str(c.source_id),
                "title": c.title,
                "confidence_score": c.confidence_score,
                "excerpt": c.excerpt,
            }
            for c in ret.citations
        ]

    recs: list[dict[str, Any]] = [
        {
            "action_type": "review_supporting_evidence",
            "advisory_only": True,
            "requires_human_approval": True,
            "rationale": (
                f"Verify supporting documents and linked transaction evidence before transitioning '{exc.exception_ref}'."
            ),
            "suggested_target_status": (
                "reviewed" if exc.status in ("open", "evidence_requested") else "approved"
            ),
        }
    ]
    if citations_out:
        recs.append(
            {
                "action_type": "apply_policy_precedent",
                "advisory_only": True,
                "requires_human_approval": True,
                "rationale": f"Cross-check cited precedent '{citations_out[0]['title']}' before partner approval.",
                "citation_ids": [c["citation_id"] for c in citations_out[:3]],
            }
        )

    return GenerateResolutionRecommendationsOutput(
        exception_id=exc.id,
        verified_facts=verified_facts,
        retrieved_citations=citations_out,
        recommended_actions=recs,
        requires_human_approval=True,
    )


# ---------------------------------------------------------------------------
# 5. Workflow & HITL Handlers
# ---------------------------------------------------------------------------
def _handle_request_human_approval(
    tctx: ToolExecutionContext, inp: RequestHumanApprovalInput
) -> RequestHumanApprovalOutput:
    firm_id = tctx.auth.active_firm_id
    assert firm_id is not None and tctx.auth.active_membership_id is not None
    target_tool = tctx.registry.get(inp.target_tool_name, inp.target_tool_version)
    if target_tool.name in ("request_human_approval", "submit_approved_action"):
        raise ValidationError("Approval workflow tools cannot recursively target themselves")
    validated_target = target_tool.input_schema.model_validate(inp.target_arguments)
    payload_dict = validated_target.model_dump(mode="json")
    client_id = inp.client_id or (
        uuid.UUID(str(payload_dict["client_id"]))
        if payload_dict.get("client_id")
        else None
    )
    _check_client_abac(tctx, client_id, require_write=True)

    req_hash = canonical_request_hash(
        {
            "tool_name": target_tool.name,
            "tool_version": target_tool.version,
            "arguments": payload_dict,
        }
    )
    with tenant_session(tctx.session_factory, firm_id) as ts:
        appr = ToolApprovalRepository(ts, firm_id).create_request(
            client_id=client_id,
            requested_by_membership_id=tctx.auth.active_membership_id,
            tool_name=target_tool.name,
            tool_version=target_tool.version,
            action_payload=payload_dict,
            request_hash=req_hash,
            rationale=inp.rationale,
            evidence_refs=inp.evidence_refs,
        )
        AuditService.record_firm_audit_event(
            ts,
            firm_id=firm_id,
            actor_user_id=tctx.auth.user_id,
            actor_membership_id=tctx.auth.active_membership_id,
            actor_role=tctx.auth.active_role_code or "member",
            action="tool.approval.requested",
            entity_type="tool_approval_request",
            entity_id=appr.id,
            new_state_ref={
                "tool_name": target_tool.name,
                "tool_version": target_tool.version,
                "request_hash": req_hash,
            },
        )
        return RequestHumanApprovalOutput(
            approval_request_id=appr.id,
            status=appr.status,
            target_tool_name=appr.tool_name,
            target_tool_version=appr.tool_version,
            request_hash=appr.request_hash,
        )


def _handle_submit_approved_action(
    tctx: ToolExecutionContext, inp: SubmitApprovedActionInput
) -> SubmitApprovedActionOutput:
    from app.services.tool_execution_service import ToolExecutionService

    exec_svc = ToolExecutionService(
        session_factory=tctx.session_factory,
        settings=tctx.settings,
        storage_adapter=tctx.storage_adapter,
        ocr_provider=tctx.ocr_provider,
        model_provider=tctx.model_provider,
        embedding_provider=tctx.embedding_provider,
        job_dispatcher=tctx.job_dispatcher,
        observability=tctx.observability,
        registry=tctx.registry,
    )
    outcome = exec_svc.execute_approved_request(
        tctx.auth, approval_request_id=inp.approval_request_id
    )
    return SubmitApprovedActionOutput(
        approval_request_id=inp.approval_request_id,
        approval_status="executed",
        executed_tool_name=outcome.tool_name,
        tool_execution_id=outcome.execution_id,
        outcome=outcome.output,
    )


def _handle_record_workflow_execution_results(
    tctx: ToolExecutionContext, inp: RecordWorkflowExecutionResultsInput
) -> RecordWorkflowExecutionResultsOutput:
    firm_id = tctx.auth.active_firm_id
    assert firm_id is not None and tctx.auth.active_membership_id is not None

    if inp.entity_type == "exception":
        exc_svc = ExceptionService(session_factory=tctx.session_factory)
        exc = exc_svc.get_exception(tctx.auth, exception_id=inp.entity_id)
        _check_client_abac(tctx, exc.client_id, require_write=True)
        if inp.add_exception_note:
            exc_svc.add_note(
                tctx.auth,
                exception_id=exc.id,
                payload=ExceptionNoteRequest(
                    body=f"[Workflow {inp.outcome_status}] {inp.summary}"
                ),
            )
    elif inp.entity_type == "reconciliation_run":
        run = ReconciliationService(session_factory=tctx.session_factory).get_run(
            tctx.auth, run_id=inp.entity_id
        )
        _check_client_abac(tctx, run.client_id, require_write=True)
    elif inp.entity_type == "accounting_period":
        period = PeriodService(session_factory=tctx.session_factory).get_period(
            tctx.auth, period_id=inp.entity_id
        )
        _check_client_abac(tctx, period.client_id, require_write=True)
    elif inp.entity_type == "client":
        _check_client_abac(tctx, inp.entity_id, require_write=True)

    with tenant_session(tctx.session_factory, firm_id) as ts:
        ev = AuditService.record_firm_audit_event(
            ts,
            firm_id=firm_id,
            actor_user_id=tctx.auth.user_id,
            actor_membership_id=tctx.auth.active_membership_id,
            actor_role=tctx.auth.active_role_code or "member",
            action="workflow.execution.recorded",
            entity_type=inp.entity_type,
            entity_id=inp.entity_id,
            new_state_ref={
                "outcome_status": inp.outcome_status,
                "summary": inp.summary[:500],
                "evidence_refs": inp.evidence_refs,
            },
        )
        return RecordWorkflowExecutionResultsOutput(
            recorded=True,
            audit_event_id=ev.id,
            entity_type=inp.entity_type,
            entity_id=inp.entity_id,
            outcome_status=inp.outcome_status,
        )


# ---------------------------------------------------------------------------
# 6. Phase 1 RAG Handler
# ---------------------------------------------------------------------------
def _handle_retrieve_financial_knowledge(
    tctx: ToolExecutionContext, inp: RetrieveFinancialKnowledgeInput
) -> RetrieveFinancialKnowledgeOutput:
    _check_client_abac(tctx, inp.client_id)
    rag_svc = RagRetrievalService(
        session_factory=tctx.session_factory,
        settings=tctx.settings,
        embedding_provider=tctx.embedding_provider,
        model_provider=tctx.model_provider,
        observability=tctx.observability,
    )
    res = rag_svc.retrieve(
        tctx.auth,
        query=inp.query,
        top_k=inp.top_k,
        client_id=inp.client_id,
        period_id=inp.period_id,
        source_types=list(inp.source_types) if inp.source_types else None,
        min_confidence=inp.min_confidence,
        max_sensitivity=inp.max_sensitivity,
    )
    return RetrieveFinancialKnowledgeOutput(
        confidence_passed=res.confidence_passed,
        top_score=res.top_score,
        citations=[
            {
                "citation_id": c.citation_id,
                "source_type": c.source_type,
                "source_id": str(c.source_id),
                "client_id": str(c.client_id) if c.client_id else None,
                "title": c.title,
                "page_number": c.page_number,
                "excerpt": c.excerpt,
                "confidence_score": c.confidence_score,
            }
            for c in res.citations
        ],
        injection_signals=res.injection_signals,
    )


def build_default_tool_registry() -> ToolRegistry:
    """Build and return the centrally governed ClientVault ToolRegistry (20 versioned tools)."""
    reg = ToolRegistry()

    definitions: list[ToolDefinition] = [
        # Financial Data (5)
        ToolDefinition(
            name="get_invoice_details",
            version="1.0.0",
            category="financial_data",
            description="Retrieve structured invoice extraction details, validation status, and correction count.",
            access_mode="read_only",
            requires_human_approval=False,
            required_permissions=("documents:read", "reconciliation:read"),
            approval_permissions=(),
            input_schema=GetInvoiceDetailsInput,
            output_schema=GetInvoiceDetailsOutput,
            handler=_handle_get_invoice_details,  # type: ignore[arg-type]
        ),
        ToolDefinition(
            name="get_vendor_information",
            version="1.0.0",
            category="financial_data",
            description="Retrieve vendor/counterparty transaction summary and linked invoice extraction IDs.",
            access_mode="read_only",
            requires_human_approval=False,
            required_permissions=("reconciliation:read", "exceptions:read"),
            approval_permissions=(),
            input_schema=GetVendorInformationInput,
            output_schema=GetVendorInformationOutput,
            handler=_handle_get_vendor_information,  # type: ignore[arg-type]
        ),
        ToolDefinition(
            name="get_transaction_records",
            version="1.0.0",
            category="financial_data",
            description="List tenant-isolated transaction records filtered by client, period, account, or status.",
            access_mode="read_only",
            requires_human_approval=False,
            required_permissions=("reconciliation:read",),
            approval_permissions=(),
            input_schema=GetTransactionRecordsInput,
            output_schema=GetTransactionRecordsOutput,
            handler=_handle_get_transaction_records,  # type: ignore[arg-type]
        ),
        ToolDefinition(
            name="get_client_financial_summary",
            version="1.0.0",
            category="financial_data",
            description="Retrieve client metadata, operational counts, open exception impact, and recent periods.",
            access_mode="read_only",
            requires_human_approval=False,
            required_permissions=("reconciliation:read",),
            approval_permissions=(),
            input_schema=GetClientFinancialSummaryInput,
            output_schema=GetClientFinancialSummaryOutput,
            handler=_handle_get_client_financial_summary,  # type: ignore[arg-type]
        ),
        ToolDefinition(
            name="get_historical_reconciliation_records",
            version="1.0.0",
            category="financial_data",
            description="Retrieve historical reconciliation runs for a client or accounting period.",
            access_mode="read_only",
            requires_human_approval=False,
            required_permissions=("reconciliation:read",),
            approval_permissions=(),
            input_schema=GetHistoricalReconciliationRecordsInput,
            output_schema=GetHistoricalReconciliationRecordsOutput,
            handler=_handle_get_historical_reconciliation_records,  # type: ignore[arg-type]
        ),
        # Reconciliation (4)
        ToolDefinition(
            name="execute_reconciliation",
            version="1.0.0",
            category="reconciliation",
            description="Create a reconciliation run via ReconciliationService (requires human approval).",
            access_mode="state_changing",
            requires_human_approval=True,
            required_permissions=("reconciliation:run",),
            approval_permissions=("reconciliation:run", "close:signoff", "adjustments:approve"),
            input_schema=ExecuteReconciliationInput,
            output_schema=ExecuteReconciliationOutput,
            handler=_handle_execute_reconciliation,  # type: ignore[arg-type]
            idempotent=True,
            max_retries=0,
        ),
        ToolDefinition(
            name="get_reconciliation_results",
            version="1.0.0",
            category="reconciliation",
            description="Retrieve reconciliation run totals, variance, and recorded match lines.",
            access_mode="read_only",
            requires_human_approval=False,
            required_permissions=("reconciliation:read",),
            approval_permissions=(),
            input_schema=GetReconciliationResultsInput,
            output_schema=GetReconciliationResultsOutput,
            handler=_handle_get_reconciliation_results,  # type: ignore[arg-type]
        ),
        ToolDefinition(
            name="identify_unmatched_transactions",
            version="1.0.0",
            category="reconciliation",
            description="Identify unmatched transactions and candidate ledger matches without mutating ledger state.",
            access_mode="read_only",
            requires_human_approval=False,
            required_permissions=("reconciliation:read",),
            approval_permissions=(),
            input_schema=IdentifyUnmatchedTransactionsInput,
            output_schema=IdentifyUnmatchedTransactionsOutput,
            handler=_handle_identify_unmatched_transactions,  # type: ignore[arg-type]
        ),
        ToolDefinition(
            name="get_discrepancy_details",
            version="1.0.0",
            category="reconciliation",
            description="Retrieve reconciliation variance matches and linked financial exceptions.",
            access_mode="read_only",
            requires_human_approval=False,
            required_permissions=("reconciliation:read", "exceptions:read"),
            approval_permissions=(),
            input_schema=GetDiscrepancyDetailsInput,
            output_schema=GetDiscrepancyDetailsOutput,
            handler=_handle_get_discrepancy_details,  # type: ignore[arg-type]
        ),
        # Document Intelligence (3)
        ToolDefinition(
            name="extract_document_information",
            version="1.0.0",
            category="document_intelligence",
            description="Trigger idempotent OCR and structured financial extraction for an AV-clean document.",
            access_mode="state_changing",
            requires_human_approval=False,
            required_permissions=("documents:upload",),
            approval_permissions=(),
            input_schema=ExtractDocumentInformationInput,
            output_schema=ExtractDocumentInformationOutput,
            handler=_handle_extract_document_information,  # type: ignore[arg-type]
            timeout_seconds=30.0,
            idempotent=True,
        ),
        ToolDefinition(
            name="validate_extracted_financial_fields",
            version="1.0.0",
            category="document_intelligence",
            description="Retrieve deterministic arithmetic and validation findings for an extraction run.",
            access_mode="read_only",
            requires_human_approval=False,
            required_permissions=("documents:read",),
            approval_permissions=(),
            input_schema=ValidateExtractedFinancialFieldsInput,
            output_schema=ValidateExtractedFinancialFieldsOutput,
            handler=_handle_validate_extracted_financial_fields,  # type: ignore[arg-type]
        ),
        ToolDefinition(
            name="get_document_metadata",
            version="1.0.0",
            category="document_intelligence",
            description="Retrieve sanitized document metadata and latest OCR summary (never exposes storage keys).",
            access_mode="read_only",
            requires_human_approval=False,
            required_permissions=("documents:read",),
            approval_permissions=(),
            input_schema=GetDocumentMetadataInput,
            output_schema=GetDocumentMetadataOutput,
            handler=_handle_get_document_metadata,  # type: ignore[arg-type]
        ),
        # Exception Management (4)
        ToolDefinition(
            name="create_exception_investigation",
            version="1.0.0",
            category="exception_management",
            description="Run advisory exception intelligence and record a strictly advisory investigation artifact.",
            access_mode="state_changing",
            requires_human_approval=False,
            required_permissions=("exceptions:investigate",),
            approval_permissions=(),
            input_schema=CreateExceptionInvestigationInput,
            output_schema=CreateExceptionInvestigationOutput,
            handler=_handle_create_exception_investigation,  # type: ignore[arg-type]
            timeout_seconds=30.0,
        ),
        ToolDefinition(
            name="get_exception_history",
            version="1.0.0",
            category="exception_management",
            description="Retrieve exception metadata and chronological assignment, note, evidence, and audit history.",
            access_mode="read_only",
            requires_human_approval=False,
            required_permissions=("exceptions:read",),
            approval_permissions=(),
            input_schema=GetExceptionHistoryInput,
            output_schema=GetExceptionHistoryOutput,
            handler=_handle_get_exception_history,  # type: ignore[arg-type]
        ),
        ToolDefinition(
            name="update_investigation_status",
            version="1.0.0",
            category="exception_management",
            description="Transition exception investigation lifecycle status (requires human approval).",
            access_mode="state_changing",
            requires_human_approval=True,
            required_permissions=("exceptions:investigate", "exceptions:review", "exceptions:approve"),
            approval_permissions=("exceptions:review", "exceptions:approve"),
            input_schema=UpdateInvestigationStatusInput,
            output_schema=UpdateInvestigationStatusOutput,
            handler=_handle_update_investigation_status,  # type: ignore[arg-type]
            idempotent=False,
            max_retries=0,
        ),
        ToolDefinition(
            name="generate_resolution_recommendations",
            version="1.0.0",
            category="exception_management",
            description="Generate evidence-backed resolution recommendations combining RAG citations and verified facts.",
            access_mode="read_only",
            requires_human_approval=False,
            required_permissions=("exceptions:investigate", "exceptions:read"),
            approval_permissions=(),
            input_schema=GenerateResolutionRecommendationsInput,
            output_schema=GenerateResolutionRecommendationsOutput,
            handler=_handle_generate_resolution_recommendations,  # type: ignore[arg-type]
        ),
        # Workflow & HITL (3)
        ToolDefinition(
            name="request_human_approval",
            version="1.0.0",
            category="workflow",
            description="Create a persisted human-in-the-loop approval request for a governed state-changing tool.",
            access_mode="state_changing",
            requires_human_approval=False,
            required_permissions=("exceptions:investigate", "reconciliation:run", "documents:upload"),
            approval_permissions=(),
            input_schema=RequestHumanApprovalInput,
            output_schema=RequestHumanApprovalOutput,
            handler=_handle_request_human_approval,  # type: ignore[arg-type]
        ),
        ToolDefinition(
            name="submit_approved_action",
            version="1.0.0",
            category="workflow",
            description="Execute a previously human-approved tool action through authorized application services.",
            access_mode="state_changing",
            requires_human_approval=False,
            required_permissions=("exceptions:approve", "exceptions:review", "reconciliation:run", "close:signoff", "adjustments:approve"),
            approval_permissions=(),
            input_schema=SubmitApprovedActionInput,
            output_schema=SubmitApprovedActionOutput,
            handler=_handle_submit_approved_action,  # type: ignore[arg-type]
            max_retries=0,
        ),
        ToolDefinition(
            name="record_workflow_execution_results",
            version="1.0.0",
            category="workflow",
            description="Record structured workflow outcomes and optional investigation notes in the audit trail.",
            access_mode="state_changing",
            requires_human_approval=False,
            required_permissions=("exceptions:investigate", "reconciliation:run"),
            approval_permissions=(),
            input_schema=RecordWorkflowExecutionResultsInput,
            output_schema=RecordWorkflowExecutionResultsOutput,
            handler=_handle_record_workflow_execution_results,  # type: ignore[arg-type]
        ),
        # Knowledge Retrieval (1)
        ToolDefinition(
            name="retrieve_financial_knowledge",
            version="1.0.0",
            category="knowledge_retrieval",
            description="Execute permission-aware Hybrid RAG retrieval across indexed financial documents and policies.",
            access_mode="read_only",
            requires_human_approval=False,
            required_permissions=("documents:read", "reconciliation:read", "exceptions:read", "audit:read"),
            approval_permissions=(),
            input_schema=RetrieveFinancialKnowledgeInput,
            output_schema=RetrieveFinancialKnowledgeOutput,
            handler=_handle_retrieve_financial_knowledge,  # type: ignore[arg-type]
        ),
    ]

    for item in definitions:
        reg.register(item)
    return reg
