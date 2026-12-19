"""Work Package MC-01B tests: currency-grouped backend aggregations across tools and RAG."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from app.ai.tools.registry import ToolExecutionContext
from app.ai.tools.schemas import GetClientFinancialSummaryInput, GetVendorInformationInput
from app.ai.tools.handlers import (
    _handle_get_client_financial_summary,
    _handle_get_vendor_information,
)
from app.core.config import AppSettings
from app.db.models.accounting import ChartOfAccount, FinancialAccount, Transaction
from app.db.models.operations import ExceptionRecord
from app.db.session import tenant_session
from app.services.auth_service import AuthContext
from app.services.rag_ingestion_service import _build_vendor_customer_records


def _admin_auth(seeded_tenants) -> AuthContext:
    return AuthContext(
        session_id=uuid.uuid4(),
        user_id=seeded_tenants.admin_user_a_id,
        email="admin@arbor.test",
        full_name="Admin User",
        user_status="active",
        email_verified=True,
        mfa_enabled=False,
        mfa_verified=True,
        mfa_pending=False,
        active_firm_id=seeded_tenants.firm_a_id,
        active_membership_id=seeded_tenants.admin_membership_a_id,
        active_role_code="firm_admin",
        permissions=frozenset(
            {
                "reconciliation:read",
                "reconciliation:run",
                "exceptions:read",
                "exceptions:investigate",
                "documents:read",
                "audit:read",
            }
        ),
        csrf_token_hash="test-csrf-hash",
    )


def test_vendor_rag_and_summary_group_mixed_currencies_without_summing(
    app_session_factory, seeded_tenants
) -> None:
    firm_a = seeded_tenants.firm_a_id
    client_a = seeded_tenants.client_a_id
    period_a = seeded_tenants.period_a_id

    tx_ids: list[uuid.UUID] = []
    with tenant_session(app_session_factory, firm_a) as ts:
        # Create separate GL + financial accounts in USD, EUR, and JPY for the same client
        fa_map: dict[str, uuid.UUID] = {}
        for idx, cur in enumerate(("USD", "EUR", "JPY"), start=1):
            coa = ChartOfAccount(
                firm_id=firm_a,
                client_id=client_a,
                account_code=f"10{idx}0-{cur}",
                account_name=f"Bank {cur}",
                account_type="asset",
                normal_balance="debit",
                currency=cur,
            )
            ts.add(coa)
            ts.flush()
            fa = FinancialAccount(
                firm_id=firm_a,
                client_id=client_a,
                gl_account_id=coa.id,
                account_name=f"Global Clearing {cur}",
                account_kind="bank",
                currency=cur,
            )
            ts.add(fa)
            ts.flush()
            fa_map[cur] = fa.id

        sample_rows = [
            ("USD", Decimal("1250.0000"), "GlobalVendor Corp"),
            ("EUR", Decimal("850.0000"), "GlobalVendor Corp"),
            ("JPY", Decimal("125000.0000"), "GlobalVendor Corp"),
        ]
        for idx, (cur, amt, cp) in enumerate(sample_rows, start=1):
            tx = Transaction(
                firm_id=firm_a,
                client_id=client_a,
                period_id=period_a,
                financial_account_id=fa_map[cur],
                source_system="bank_statement",
                external_transaction_ref=f"GV-{cur}-{idx}",
                idempotency_key=f"mc01b-{uuid.uuid4().hex}",
                transaction_date=date(2026, 12, 5),
                direction="debit",
                amount=amt,
                currency=cur,
                description=f"{cur} vendor payment",
                counterparty_name=cp,
                status="posted",
                raw_payload_hash="a" * 64,
            )
            ts.add(tx)
            ts.flush()
            tx_ids.append(tx.id)

        # Mixed-currency exceptions on same client
        for idx, (cur, amt) in enumerate(
            [("USD", Decimal("300.0000")), ("EUR", Decimal("200.0000"))], start=1
        ):
            ts.add(
                ExceptionRecord(
                    firm_id=firm_a,
                    client_id=client_a,
                    period_id=period_a,
                    exception_ref=f"EX-MC-{uuid.uuid4().hex[:6]}",
                    title=f"Mixed {cur} discrepancy",
                    flagged_reason="Currency variance",
                    required_action="Verify invoice",
                    severity="medium",
                    impact_amount=amt,
                    currency=cur,
                    status="open",
                )
            )
        ts.flush()

        # Verify RAG vendor summary preserves independent currency totals and tx provenance
        rag_recs = _build_vendor_customer_records(ts, firm_a)
        gv_rec = next(r for r in rag_recs if "GlobalVendor Corp" in r.title)
        assert gv_rec.metadata["totals_by_currency"] == {
            "EUR": "850.0000",
            "JPY": "125000.0000",
            "USD": "1250.0000",
        }
        assert "127100" not in gv_rec.raw_text
        assert "EUR 850.0000" in gv_rec.raw_text
        assert "JPY 125000.0000" in gv_rec.raw_text
        assert "USD 1250.0000" in gv_rec.raw_text
        for tid in tx_ids:
            assert str(tid) in gv_rec.metadata["transaction_ids"]

    tctx = ToolExecutionContext(
        auth=_admin_auth(seeded_tenants),
        session_factory=app_session_factory,
        settings=AppSettings(env="test"),
        storage_adapter=None,
        ocr_provider=None,
        model_provider=None,
        embedding_provider=None,
        job_dispatcher=None,
        observability=None,
        registry=None,  # type: ignore[arg-type]
    )

    vendor_out = _handle_get_vendor_information(
        tctx,
        GetVendorInformationInput(client_id=client_a, vendor_name="GlobalVendor"),
    )
    assert vendor_out.currencies == ["EUR", "JPY", "USD"]
    assert vendor_out.totals_by_currency == {
        "EUR": "850.0000",
        "JPY": "125000.0000",
        "USD": "1250.0000",
    }
    assert vendor_out.aggregate_amount is None  # Never emit misleading cross-currency total
    assert set(tx_ids).issubset(set(vendor_out.transaction_ids))

    client_summary = _handle_get_client_financial_summary(
        tctx,
        GetClientFinancialSummaryInput(client_id=client_a),
    )
    assert "USD" in client_summary.open_exception_impact_by_currency
    assert "EUR" in client_summary.open_exception_impact_by_currency
    assert client_summary.total_open_exception_impact is None
