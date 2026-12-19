"""MC-01E tests: Client functional currency governance across empty, draft, posted, ledger, and multi-currency account states."""

from __future__ import annotations

import base64
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import AppSettings
from app.core.exceptions import ConflictError
from app.db.models.accounting import (
    AccountingPeriod,
    ChartOfAccount,
    FinancialAccount,
    LedgerEntry,
    Transaction,
)
from app.db.models.governance import AuditEvent
from app.db.session import tenant_session
from app.main import create_app
from app.schemas.clients import ClientCreateRequest, ClientUpdateRequest
from app.services.auth_service import AuthContext
from app.services.client_service import ClientService
from tests.conftest import SeededTenants
from tests.test_phase3_auth_and_sessions import _create_verified_user
from tests.test_phase4_transactions_and_documents import _login

ROLE_ADMIN = uuid.UUID("10000000-0000-4000-8000-000000000001")


def _make_app(app_engine):
    mfa_key = base64.urlsafe_b64encode(b"mc01e-client-mfa-test-key-32by00").decode("ascii")
    settings = AppSettings(
        env="test",
        database_url=SecretStr(app_engine.url.render_as_string(hide_password=False)),
        argon2_time_cost=1,
        argon2_memory_cost_kib=16384,
        argon2_parallelism=1,
        session_cookie_secure=False,
        mfa_encryption_key=SecretStr(mfa_key),
    )
    return create_app(settings, engine_override=app_engine)


def _admin_auth(seeded_tenants: SeededTenants) -> AuthContext:
    return AuthContext(
        session_id=uuid.uuid4(),
        user_id=seeded_tenants.admin_user_a_id,
        email="admin@arbor.test",
        full_name="Admin A",
        user_status="active",
        email_verified=True,
        mfa_enabled=False,
        mfa_verified=True,
        mfa_pending=False,
        active_firm_id=seeded_tenants.firm_a_id,
        active_membership_id=seeded_tenants.admin_membership_a_id,
        active_role_code="firm_admin",
        permissions=frozenset({"users:manage", "close:signoff", "reconciliation:read"}),
        csrf_token_hash="hash-mc01e",
    )


def test_client_currency_governance_all_lifecycle_states(
    app_engine, app_session_factory, seeded_tenants: SeededTenants
) -> None:
    svc = ClientService(session_factory=app_session_factory)
    auth = _admin_auth(seeded_tenants)
    firm_a = seeded_tenants.firm_a_id

    # Case 1: Client with NO financial records -> currency update allowed + audited
    c_empty, _ = svc.create_client(
        auth,
        ClientCreateRequest(
            client_code=f"MC01E-EMPTY-{uuid.uuid4().hex[:6]}",
            legal_name="Empty Treasury Client",
            functional_currency="USD",
        ),
    )
    c_empty_upd = svc.update_client(
        auth,
        client_id=c_empty.id,
        payload=ClientUpdateRequest(functional_currency="EUR"),
    )
    assert c_empty_upd.functional_currency == "EUR"

    # Case 2: Client with multiple currency accounts (USD, EUR, JPY) & no transactions
    # Functional currency update allowed, and account currencies MUST NOT be silently mutated
    c_multi, _ = svc.create_client(
        auth,
        ClientCreateRequest(
            client_code=f"MC01E-MULTI-{uuid.uuid4().hex[:6]}",
            legal_name="Multi Account Holdings",
            functional_currency="USD",
        ),
    )
    coa_ids: dict[str, uuid.UUID] = {}
    fa_ids: dict[str, uuid.UUID] = {}
    with tenant_session(app_session_factory, firm_a) as ts:
        for idx, cur in enumerate(("USD", "EUR", "JPY"), start=1):
            coa = ChartOfAccount(
                firm_id=firm_a,
                client_id=c_multi.id,
                account_code=f"10{idx}0-{cur}",
                account_name=f"Multi {cur}",
                account_type="asset",
                normal_balance="debit",
                currency=cur,
            )
            ts.add(coa)
            ts.flush()
            coa_ids[cur] = coa.id
            fa = FinancialAccount(
                firm_id=firm_a,
                client_id=c_multi.id,
                gl_account_id=coa.id,
                account_kind="bank",
                account_name=f"Operating {cur}",
                currency=cur,
            )
            ts.add(fa)
            ts.flush()
            fa_ids[cur] = fa.id

    c_multi_upd = svc.update_client(
        auth,
        client_id=c_multi.id,
        payload=ClientUpdateRequest(functional_currency="GBP"),
    )
    assert c_multi_upd.functional_currency == "GBP"
    with tenant_session(app_session_factory, firm_a) as ts:
        for cur in ("USD", "EUR", "JPY"):
            assert ts.get(ChartOfAccount, coa_ids[cur]).currency == cur  # type: ignore[union-attr]
            assert ts.get(FinancialAccount, fa_ids[cur]).currency == cur  # type: ignore[union-attr]
        audit = ts.execute(
            select(AuditEvent)
            .where(
                AuditEvent.firm_id == firm_a,
                AuditEvent.entity_id == c_multi.id,
                AuditEvent.action == "client.updated",
            )
            .order_by(AuditEvent.occurred_at.desc())
        ).scalars().first()
        assert audit is not None
        assert audit.new_state_ref["preserved_financial_account_currencies"] == [
            "EUR",
            "JPY",
            "USD",
        ]

    # Case 3: Client with DRAFT ('imported') transactions -> rejected cleanly
    with tenant_session(app_session_factory, firm_a) as ts:
        period_multi = AccountingPeriod(
            firm_id=firm_a,
            client_id=c_multi.id,
            period_code="2026-12",
            period_name="Dec 2026",
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 31),
        )
        ts.add(period_multi)
        ts.flush()
        draft_tx = Transaction(
            firm_id=firm_a,
            client_id=c_multi.id,
            period_id=period_multi.id,
            financial_account_id=fa_ids["EUR"],
            source_system="bank_statement",
            external_transaction_ref="MC01E-DRAFT-1",
            idempotency_key=f"mc01e-draft-{uuid.uuid4().hex}",
            transaction_date=date(2026, 12, 10),
            direction="debit",
            amount=Decimal("450.00"),
            currency="EUR",
            description="Draft FX transaction",
            status="imported",
            raw_payload_hash="c" * 64,
        )
        ts.add(draft_tx)
        ts.flush()

    with pytest.raises(ConflictError, match="draft/imported"):
        svc.update_client(
            auth,
            client_id=c_multi.id,
            payload=ClientUpdateRequest(functional_currency="KWD"),
        )

    # Case 4: Client with POSTED transactions -> rejected cleanly, while legal_name updates fine
    c_posted, _ = svc.create_client(
        auth,
        ClientCreateRequest(
            client_code=f"MC01E-POST-{uuid.uuid4().hex[:6]}",
            legal_name="Posted Activity Client",
            functional_currency="USD",
        ),
    )
    with tenant_session(app_session_factory, firm_a) as ts:
        p_post = AccountingPeriod(
            firm_id=firm_a,
            client_id=c_posted.id,
            period_code="2026-12",
            period_name="Dec 2026",
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 31),
        )
        ts.add(p_post)
        ts.flush()
        coa_p = ChartOfAccount(
            firm_id=firm_a,
            client_id=c_posted.id,
            account_code="1010-USD",
            account_name="USD Bank",
            account_type="asset",
            normal_balance="debit",
            currency="USD",
        )
        ts.add(coa_p)
        ts.flush()
        fa_p = FinancialAccount(
            firm_id=firm_a,
            client_id=c_posted.id,
            gl_account_id=coa_p.id,
            account_kind="bank",
            account_name="USD Main",
            currency="USD",
        )
        ts.add(fa_p)
        ts.flush()
        posted_tx = Transaction(
            firm_id=firm_a,
            client_id=c_posted.id,
            period_id=p_post.id,
            financial_account_id=fa_p.id,
            source_system="bank_statement",
            external_transaction_ref="MC01E-POST-1",
            idempotency_key=f"mc01e-post-{uuid.uuid4().hex}",
            transaction_date=date(2026, 12, 11),
            posted_at=datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc),
            direction="credit",
            amount=Decimal("1000.00"),
            currency="USD",
            description="Posted USD wire",
            status="posted",
            raw_payload_hash="d" * 64,
        )
        ts.add(posted_tx)
        ts.flush()

    with pytest.raises(ConflictError, match="posted transactions"):
        svc.update_client(
            auth,
            client_id=c_posted.id,
            payload=ClientUpdateRequest(functional_currency="EUR"),
        )
    renamed = svc.update_client(
        auth,
        client_id=c_posted.id,
        payload=ClientUpdateRequest(legal_name="Posted Activity Client Renamed"),
    )
    assert renamed.legal_name == "Posted Activity Client Renamed"

    # Case 5: Client with EXISTING LEDGER ENTRIES (without posted status check bypass) + API 409/422 check
    c_ledger, _ = svc.create_client(
        auth,
        ClientCreateRequest(
            client_code=f"MC01E-LEDG-{uuid.uuid4().hex[:6]}",
            legal_name="Ledger Activity Client",
            functional_currency="JPY",
        ),
    )
    with tenant_session(app_session_factory, firm_a) as ts:
        p_ledg = AccountingPeriod(
            firm_id=firm_a,
            client_id=c_ledger.id,
            period_code="2026-12",
            period_name="Dec 2026",
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 31),
        )
        ts.add(p_ledg)
        ts.flush()
        coa_l = ChartOfAccount(
            firm_id=firm_a,
            client_id=c_ledger.id,
            account_code="1010-JPY",
            account_name="Tokyo Bank",
            account_type="asset",
            normal_balance="debit",
            currency="JPY",
        )
        ts.add(coa_l)
        ts.flush()
        le = LedgerEntry(
            firm_id=firm_a,
            client_id=c_ledger.id,
            period_id=p_ledg.id,
            gl_account_id=coa_l.id,
            journal_batch_ref="JE-MC01E-1",
            entry_date=date(2026, 12, 12),
            debit_amount=Decimal("50000"),
            credit_amount=Decimal("0"),
            currency="JPY",
            status="posted",
        )
        ts.add(le)
        ts.flush()

    app = _make_app(app_engine)
    admin_email = f"mc01e-admin-{uuid.uuid4().hex[:6]}@firm-a.test"
    pw = "StrongMc01ePass!123"
    _create_verified_user(
        app_session_factory,
        email=admin_email,
        password=pw,
        firm_id=firm_a,
        role_id=ROLE_ADMIN,
    )
    with TestClient(app) as client:
        hdrs = _login(client, email=admin_email, password=pw, firm_id=firm_a)
        conflict = client.patch(
            f"/api/v1/clients/{c_ledger.id}",
            headers=hdrs,
            json={"functional_currency": "USD"},
        )
        assert conflict.status_code == 409, conflict.text

        bad_iso = client.patch(
            f"/api/v1/clients/{c_empty.id}",
            headers=hdrs,
            json={"functional_currency": "DEM"},
        )
        assert bad_iso.status_code == 422, bad_iso.text
