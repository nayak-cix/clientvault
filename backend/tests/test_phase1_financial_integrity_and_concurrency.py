"""Phase 1 tests: Financial data integrity, precision, state transitions, and concurrency."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db.session import tenant_session
from tests.conftest import SeededTenants


def test_duplicate_transaction_import_prevented(
    app_session_factory, seeded_tenants: SeededTenants
) -> None:
    sample_sha = "b" * 64
    # Duplicate (firm_id, financial_account_id, external_transaction_ref)
    with pytest.raises(IntegrityError):
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.execute(
                text(
                    """
                    INSERT INTO transactions
                      (firm_id, client_id, period_id, financial_account_id, source_system,
                       external_transaction_ref, idempotency_key, transaction_date, direction,
                       amount, currency, description, status, raw_payload_hash)
                    VALUES
                      (:f, :c, :p, :fa, 'bank_statement', 'BS-DEC-1048', 'imp-new-key',
                       '2026-12-08', 'debit', 100.0000, 'INR', 'Dup ref', 'imported', :h)
                    """
                ),
                {
                    "f": seeded_tenants.firm_a_id,
                    "c": seeded_tenants.client_a_id,
                    "p": seeded_tenants.period_a_id,
                    "fa": seeded_tenants.fin_acc_a_id,
                    "h": sample_sha,
                },
            )

    # Duplicate (firm_id, idempotency_key)
    with pytest.raises(IntegrityError):
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.execute(
                text(
                    """
                    INSERT INTO transactions
                      (firm_id, client_id, period_id, financial_account_id, source_system,
                       external_transaction_ref, idempotency_key, transaction_date, direction,
                       amount, currency, description, status, raw_payload_hash)
                    VALUES
                      (:f, :c, :p, :fa, 'bank_statement', 'BS-DEC-UNIQUE', 'imp-arbor-1048',
                       '2026-12-08', 'debit', 100.0000, 'INR', 'Dup idemp', 'imported', :h)
                    """
                ),
                {
                    "f": seeded_tenants.firm_a_id,
                    "c": seeded_tenants.client_a_id,
                    "p": seeded_tenants.period_a_id,
                    "fa": seeded_tenants.fin_acc_a_id,
                    "h": sample_sha,
                },
            )


def test_monetary_numeric_precision_and_immutable_posted_history(
    app_session_factory, seeded_tenants: SeededTenants
) -> None:
    exact_val = Decimal("1234567890.1234")
    tx_id = uuid.uuid4()
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
        s.execute(
            text(
                """
                INSERT INTO transactions
                  (id, firm_id, client_id, period_id, financial_account_id, source_system,
                   external_transaction_ref, idempotency_key, transaction_date, direction,
                   amount, currency, description, status, raw_payload_hash)
                VALUES
                  (:id, :f, :c, :p, :fa, 'general_ledger', 'GL-PREC-01', 'imp-prec-01',
                   '2026-12-08', 'credit', :amt, 'INR', 'Precision test', 'posted', :h)
                """
            ),
            {
                "id": tx_id,
                "f": seeded_tenants.firm_a_id,
                "c": seeded_tenants.client_a_id,
                "p": seeded_tenants.period_a_id,
                "fa": seeded_tenants.fin_acc_a_id,
                "amt": exact_val,
                "h": "c" * 64,
            },
        )
        stored = s.execute(
            text("SELECT amount FROM transactions WHERE id = :id"),
            {"id": tx_id},
        ).scalar_one()
        assert isinstance(stored, Decimal)
        assert stored == exact_val

    # Attempting to overwrite posted transaction amount fails
    with pytest.raises(DBAPIError, match="Immutable financial fields"):
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.execute(
                text("UPDATE transactions SET amount = 1.0000 WHERE id = :id"),
                {"id": tx_id},
            )

    # Explicit reversal transaction succeeds and links back to original
    rev_id = uuid.uuid4()
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
        s.execute(
            text(
                """
                INSERT INTO transactions
                  (id, firm_id, client_id, period_id, financial_account_id, source_system,
                   external_transaction_ref, idempotency_key, transaction_date, direction,
                   amount, currency, description, status, reverses_transaction_id, raw_payload_hash)
                VALUES
                  (:rev, :f, :c, :p, :fa, 'general_ledger', 'GL-PREC-01-REV', 'imp-prec-01-rev',
                   '2026-12-08', 'debit', :amt, 'INR', 'Explicit reversal', 'posted', :orig, :h)
                """
            ),
            {
                "rev": rev_id,
                "f": seeded_tenants.firm_a_id,
                "c": seeded_tenants.client_a_id,
                "p": seeded_tenants.period_a_id,
                "fa": seeded_tenants.fin_acc_a_id,
                "amt": exact_val,
                "orig": tx_id,
                "h": "d" * 64,
            },
        )


def test_invalid_state_transitions_and_separation_of_duties(
    app_session_factory, seeded_tenants: SeededTenants
) -> None:
    # Cannot jump exception directly from open -> approved
    with pytest.raises(DBAPIError, match="Invalid exception status transition"):
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.execute(
                text("UPDATE exceptions SET status = 'approved' WHERE id = :id"),
                {"id": seeded_tenants.exc_a_id},
            )

    # Approval decision enforces separation of duties (requester != decider)
    with pytest.raises(IntegrityError):
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.execute(
                text(
                    """
                    INSERT INTO approval_decisions
                      (firm_id, client_id, period_id, target_type, exception_id,
                       requested_by_membership_id, decided_by_membership_id,
                       decision_status, decision_rationale)
                    VALUES
                      (:f, :c, :p, 'exception_resolution', :eid,
                       :m1, :m1, 'approved', 'Self-approval must fail')
                    """
                ),
                {
                    "f": seeded_tenants.firm_a_id,
                    "c": seeded_tenants.client_a_id,
                    "p": seeded_tenants.period_a_id,
                    "eid": seeded_tenants.exc_a_id,
                    "m1": seeded_tenants.admin_membership_a_id,
                },
            )

    # AI investigation record cannot disable advisory-only flag
    with pytest.raises(IntegrityError):
        with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
            s.execute(
                text(
                    """
                    INSERT INTO investigation_records
                      (firm_id, exception_id, source_provenance, is_ai_advisory, ai_summary)
                    VALUES (:f, :eid, 'bank_feed', false, 'Bypass attempt')
                    """
                ),
                {"f": seeded_tenants.firm_a_id, "eid": seeded_tenants.exc_a_id},
            )


def test_optimistic_concurrency_conflict_detection(
    app_session_factory, seeded_tenants: SeededTenants
) -> None:
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s:
        current_ver = s.execute(
            text("SELECT version FROM exceptions WHERE id = :id"),
            {"id": seeded_tenants.exc_a_id},
        ).scalar_one()

    # Worker 1 updates exception with current_ver -> succeeds and increments version
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s1:
        r1 = s1.execute(
            text(
                """
                UPDATE exceptions
                SET status = 'reviewed'
                WHERE id = :id AND version = :ver
                """
            ),
            {"id": seeded_tenants.exc_a_id, "ver": current_ver},
        )
        assert r1.rowcount == 1

    # Stale Worker 2 attempts update with stale current_ver -> 0 rows affected (conflict detected)
    with tenant_session(app_session_factory, seeded_tenants.firm_a_id) as s2:
        r2 = s2.execute(
            text(
                """
                UPDATE exceptions
                SET status = 'escalated'
                WHERE id = :id AND version = :ver
                """
            ),
            {"id": seeded_tenants.exc_a_id, "ver": current_ver},
        )
        assert r2.rowcount == 0
