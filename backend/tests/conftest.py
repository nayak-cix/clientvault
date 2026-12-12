"""Isolated PostgreSQL 15 test harness for ClientVault Phase 1 verification."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db.session import create_db_engine, tenant_session  # noqa: E402

PG_BIN = Path("/usr/lib/postgresql/15/bin")


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@dataclass(frozen=True)
class ClusterUrls:
    migrator_url: str
    app_url: str
    port: int
    db_name: str
    restore_db_name: str


@pytest.fixture(scope="session")
def pg_cluster() -> Iterator[ClusterUrls]:
    """Start an ephemeral, isolated PostgreSQL 15 cluster for Phase 1 tests."""
    initdb = PG_BIN / "initdb"
    pg_ctl = PG_BIN / "pg_ctl"
    psql = PG_BIN / "psql"
    if not initdb.exists() or not pg_ctl.exists():
        pytest.skip("PostgreSQL 15 binaries not found under /usr/lib/postgresql/15/bin")

    port = _find_free_port()
    tmpdir = Path(tempfile.mkdtemp(prefix="cv_pg15_"))
    data_dir = tmpdir / "data"
    log_file = tmpdir / "postgres.log"

    subprocess.run(
        [
            str(initdb),
            "-D",
            str(data_dir),
            "-U",
            "postgres",
            "--auth=trust",
            "--encoding=UTF8",
            "--locale=C.UTF-8",
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    subprocess.run(
        [
            str(pg_ctl),
            "-D",
            str(data_dir),
            "-l",
            str(log_file),
            "-o",
            f"-p {port} -h 127.0.0.1 -k {tmpdir} -c timezone=UTC",
            "-w",
            "start",
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    try:
        bootstrap_sql = """
        CREATE ROLE clientvault_migrator LOGIN PASSWORD 'migrator_test_pw';
        CREATE ROLE clientvault_app LOGIN PASSWORD 'app_test_pw' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
        CREATE DATABASE clientvault_test OWNER clientvault_migrator;
        CREATE DATABASE clientvault_restore_test OWNER clientvault_migrator;
        """
        subprocess.run(
            [
                str(psql),
                "-h",
                "127.0.0.1",
                "-p",
                str(port),
                "-U",
                "postgres",
                "-d",
                "postgres",
                "-v",
                "ON_ERROR_STOP=1",
            ],
            input=bootstrap_sql,
            check=True,
            capture_output=True,
            text=True,
        )

        # Grant pgcrypto creation permission inside test DB to migrator
        subprocess.run(
            [
                str(psql),
                "-h",
                "127.0.0.1",
                "-p",
                str(port),
                "-U",
                "postgres",
                "-d",
                "clientvault_test",
                "-c",
                "ALTER USER clientvault_migrator WITH SUPERUSER;",
            ],
            check=True,
            capture_output=True,
            text=True,
        )

        migrator_url = f"postgresql+psycopg://clientvault_migrator:migrator_test_pw@127.0.0.1:{port}/clientvault_test"
        app_url = f"postgresql+psycopg://clientvault_app:app_test_pw@127.0.0.1:{port}/clientvault_test"

        # Run initial Alembic migration cleanly
        alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        os.environ["CLIENTVAULT_MIGRATOR_DATABASE_URL"] = migrator_url
        command.upgrade(alembic_cfg, "head")

        # Drop superuser from migrator after extension creation so FORCE RLS applies uniformly
        subprocess.run(
            [
                str(psql),
                "-h",
                "127.0.0.1",
                "-p",
                str(port),
                "-U",
                "postgres",
                "-d",
                "clientvault_test",
                "-c",
                "ALTER USER clientvault_migrator WITH NOSUPERUSER NOBYPASSRLS;",
            ],
            check=True,
            capture_output=True,
            text=True,
        )

        yield ClusterUrls(
            migrator_url=migrator_url,
            app_url=app_url,
            port=port,
            db_name="clientvault_test",
            restore_db_name="clientvault_restore_test",
        )
    finally:
        subprocess.run(
            [str(pg_ctl), "-D", str(data_dir), "-m", "immediate", "-w", "stop"],
            check=False,
            capture_output=True,
        )
        shutil.rmtree(tmpdir, ignore_errors=True)


@pytest.fixture(scope="session")
def app_engine(pg_cluster: ClusterUrls) -> Iterator[Engine]:
    engine = create_db_engine(pg_cluster.app_url, pool_size=5, max_overflow=5)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def migrator_engine(pg_cluster: ClusterUrls) -> Iterator[Engine]:
    engine = create_engine(pg_cluster.migrator_url, future=True)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def app_session_factory(app_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=app_engine, expire_on_commit=False, future=True)


@dataclass(frozen=True)
class SeededTenants:
    firm_a_id: uuid.UUID
    firm_b_id: uuid.UUID
    admin_user_a_id: uuid.UUID
    preparer_user_a_id: uuid.UUID
    admin_membership_a_id: uuid.UUID
    preparer_membership_a_id: uuid.UUID
    admin_membership_b_id: uuid.UUID
    client_a_id: uuid.UUID
    client_b_id: uuid.UUID
    period_a_id: uuid.UUID
    period_b_id: uuid.UUID
    coa_a_id: uuid.UUID
    coa_b_id: uuid.UUID
    fin_acc_a_id: uuid.UUID
    fin_acc_b_id: uuid.UUID
    tx_a_id: uuid.UUID
    tx_b_id: uuid.UUID
    exc_a_id: uuid.UUID
    exc_b_id: uuid.UUID
    retention_a_id: uuid.UUID
    doc_a_id: uuid.UUID


@pytest.fixture(scope="session")
def seeded_tenants(app_session_factory: sessionmaker[Session]) -> SeededTenants:
    """Populate deterministic Firm A and Firm B records for Phase 1 tests."""
    firm_a = uuid.UUID("aaaaaaaa-0000-4000-8000-000000000001")
    firm_b = uuid.UUID("bbbbbbbb-0000-4000-8000-000000000002")

    user_a_admin = uuid.UUID("11111111-0000-4000-8000-000000000001")
    user_a_prep = uuid.UUID("11111111-0000-4000-8000-000000000002")
    user_b_admin = uuid.UUID("22222222-0000-4000-8000-000000000001")

    mem_a_admin = uuid.UUID("33333333-0000-4000-8000-000000000001")
    mem_a_prep = uuid.UUID("33333333-0000-4000-8000-000000000002")
    mem_b_admin = uuid.UUID("44444444-0000-4000-8000-000000000001")

    partner_role = uuid.UUID("10000000-0000-4000-8000-000000000002")
    preparer_role = uuid.UUID("10000000-0000-4000-8000-000000000004")

    client_a = uuid.UUID("55555555-0000-4000-8000-000000000001")
    client_b = uuid.UUID("66666666-0000-4000-8000-000000000002")

    period_a = uuid.UUID("77777777-0000-4000-8000-000000000001")
    period_b = uuid.UUID("88888888-0000-4000-8000-000000000002")

    coa_a = uuid.UUID("99999999-0000-4000-8000-000000000001")
    coa_b = uuid.UUID("99999999-0000-4000-8000-000000000002")

    fin_a = uuid.UUID("aaaaaaaa-1111-4000-8000-000000000001")
    fin_b = uuid.UUID("bbbbbbbb-1111-4000-8000-000000000002")

    tx_a = uuid.UUID("aaaaaaaa-2222-4000-8000-000000000001")
    tx_b = uuid.UUID("bbbbbbbb-2222-4000-8000-000000000002")

    exc_a = uuid.UUID("aaaaaaaa-3333-4000-8000-000000000001")
    exc_b = uuid.UUID("bbbbbbbb-3333-4000-8000-000000000002")

    ret_a = uuid.UUID("aaaaaaaa-4444-4000-8000-000000000001")
    doc_a = uuid.UUID("aaaaaaaa-5555-4000-8000-000000000001")

    sample_sha = "a" * 64
    sample_argon2 = "$argon2id$v=19$m=65536,t=3,p=4$dGVzdHNhbHQ$dGVzdGhhc2g"

    with tenant_session(app_session_factory, firm_a) as s:
        s.execute(
            text(
                """
                INSERT INTO firms (id, firm_code, legal_name, base_currency, timezone)
                VALUES (:id, 'arbor-co', 'Arbor & Co. Chartered Accountants', 'INR', 'Asia/Kolkata')
                """
            ),
            {"id": firm_a},
        )
        s.execute(
            text(
                """
                INSERT INTO users (id, email, full_name, password_hash, password_algo, mfa_enabled)
                VALUES
                  (:u1, 'arjun@arbor.example', 'Arjun Nair', :pw, 'argon2id', true),
                  (:u2, 'meera@arbor.example', 'Meera Krishnan', :pw, 'argon2id', true)
                """
            ),
            {"u1": user_a_admin, "u2": user_a_prep, "pw": sample_argon2},
        )
        s.execute(
            text(
                """
                INSERT INTO firm_memberships (id, firm_id, user_id, role_id, status)
                VALUES
                  (:m1, :f, :u1, :r1, 'active'),
                  (:m2, :f, :u2, :r2, 'active')
                """
            ),
            {"m1": mem_a_admin, "m2": mem_a_prep, "f": firm_a, "u1": user_a_admin, "u2": user_a_prep, "r1": partner_role, "r2": preparer_role},
        )
        s.execute(
            text(
                """
                INSERT INTO clients (id, firm_id, client_code, legal_name, sector, functional_currency)
                VALUES (:cid, :f, 'NC-01', 'Northstar Components Pvt. Ltd.', 'Manufacturing', 'INR')
                """
            ),
            {"cid": client_a, "f": firm_a},
        )
        s.execute(
            text(
                """
                INSERT INTO accounting_periods (id, firm_id, client_id, period_code, period_name, start_date, end_date, close_status, close_progress_pct)
                VALUES (:pid, :f, :cid, '2026-12', 'Dec 2026', '2026-12-01', '2026-12-31', 'in_progress', 68.00)
                """
            ),
            {"pid": period_a, "f": firm_a, "cid": client_a},
        )
        s.execute(
            text(
                """
                INSERT INTO chart_of_accounts (id, firm_id, client_id, account_code, account_name, account_type, normal_balance, currency)
                VALUES (:coa, :f, :cid, '1010', 'Operating Bank', 'asset', 'debit', 'INR')
                """
            ),
            {"coa": coa_a, "f": firm_a, "cid": client_a},
        )
        s.execute(
            text(
                """
                INSERT INTO financial_accounts (id, firm_id, client_id, gl_account_id, account_name, account_kind, institution_name, account_mask, currency)
                VALUES (:fa, :f, :cid, :coa, 'Operating Bank · HDFC', 'bank', 'HDFC Bank', '****4821', 'INR')
                """
            ),
            {"fa": fin_a, "f": firm_a, "cid": client_a, "coa": coa_a},
        )
        s.execute(
            text(
                """
                INSERT INTO transactions (id, firm_id, client_id, period_id, financial_account_id, source_system, external_transaction_ref, idempotency_key, transaction_date, direction, amount, currency, description, status, raw_payload_hash)
                VALUES (:tx, :f, :cid, :pid, :fa, 'bank_statement', 'BS-DEC-1048', 'imp-arbor-1048', '2026-12-08', 'debit', :amt, 'INR', 'Clearing variance item', 'posted', :h)
                """
            ),
            {"tx": tx_a, "f": firm_a, "cid": client_a, "pid": period_a, "fa": fin_a, "amt": Decimal("482600.0000"), "h": sample_sha},
        )
        s.execute(
            text(
                """
                INSERT INTO exceptions (id, firm_id, client_id, period_id, financial_account_id, transaction_id, exception_ref, title, flagged_reason, required_action, classification, severity, materiality, impact_amount, currency, status, assignee_membership_id)
                VALUES (:eid, :f, :cid, :pid, :fa, :tx, 'EX-2048', 'Bank balance variance', 'Bank statement vs general ledger delta', 'Verify in-transit deposits', 'system_anomaly', 'high', 'material', :amt, 'INR', 'open', :m1)
                """
            ),
            {"eid": exc_a, "f": firm_a, "cid": client_a, "pid": period_a, "fa": fin_a, "tx": tx_a, "amt": Decimal("482600.0000"), "m1": mem_a_admin},
        )
        s.execute(
            text(
                """
                INSERT INTO retention_policies (id, firm_id, record_category, retention_days, legal_framework)
                VALUES (:rid, :f, 'document_evidence', 2920, 'STATUTORY_TAX')
                """
            ),
            {"rid": ret_a, "f": firm_a},
        )
        s.execute(
            text(
                """
                INSERT INTO documents (id, firm_id, client_id, period_id, storage_backend, storage_key, original_filename, mime_type, byte_size, sha256_digest, encryption_key_id, uploaded_by_membership_id, retention_policy_id, legal_hold)
                VALUES (:did, :f, :cid, :pid, 'configurable_fs', 'firms/arbor/dec2026/bs-1048.pdf', 'bank-statement-dec.pdf', 'application/pdf', 204800, :h, 'local-dev-kms-key-v1', :m1, :rid, true)
                """
            ),
            {"did": doc_a, "f": firm_a, "cid": client_a, "pid": period_a, "h": sample_sha, "m1": mem_a_admin, "rid": ret_a},
        )

    with tenant_session(app_session_factory, firm_b) as s:
        s.execute(
            text(
                """
                INSERT INTO firms (id, firm_code, legal_name, base_currency, timezone)
                VALUES (:id, 'beacon-llp', 'Beacon Accounting LLP', 'USD', 'America/New_York')
                """
            ),
            {"id": firm_b},
        )
        s.execute(
            text(
                """
                INSERT INTO users (id, email, full_name, password_hash, password_algo, mfa_enabled)
                VALUES (:u1, 'claire@beacon.example', 'Claire Vance', :pw, 'argon2id', true)
                """
            ),
            {"u1": user_b_admin, "pw": sample_argon2},
        )
        s.execute(
            text(
                """
                INSERT INTO firm_memberships (id, firm_id, user_id, role_id, status)
                VALUES (:m1, :f, :u1, :r1, 'active')
                """
            ),
            {"m1": mem_b_admin, "f": firm_b, "u1": user_b_admin, "r1": partner_role},
        )
        s.execute(
            text(
                """
                INSERT INTO clients (id, firm_id, client_code, legal_name, sector, functional_currency)
                VALUES (:cid, :f, 'BX-01', 'Beacon Logistics Inc.', 'Logistics', 'USD')
                """
            ),
            {"cid": client_b, "f": firm_b},
        )
        s.execute(
            text(
                """
                INSERT INTO accounting_periods (id, firm_id, client_id, period_code, period_name, start_date, end_date, close_status, close_progress_pct)
                VALUES (:pid, :f, :cid, '2026-12', 'Dec 2026', '2026-12-01', '2026-12-31', 'open', 25.00)
                """
            ),
            {"pid": period_b, "f": firm_b, "cid": client_b},
        )
        s.execute(
            text(
                """
                INSERT INTO chart_of_accounts (id, firm_id, client_id, account_code, account_name, account_type, normal_balance, currency)
                VALUES (:coa, :f, :cid, '1000', 'Primary Checking', 'asset', 'debit', 'USD')
                """
            ),
            {"coa": coa_b, "f": firm_b, "cid": client_b},
        )
        s.execute(
            text(
                """
                INSERT INTO financial_accounts (id, firm_id, client_id, gl_account_id, account_name, account_kind, institution_name, account_mask, currency)
                VALUES (:fa, :f, :cid, :coa, 'Primary Checking', 'bank', 'First Horizon', '****9910', 'USD')
                """
            ),
            {"fa": fin_b, "f": firm_b, "cid": client_b, "coa": coa_b},
        )
        s.execute(
            text(
                """
                INSERT INTO transactions (id, firm_id, client_id, period_id, financial_account_id, source_system, external_transaction_ref, idempotency_key, transaction_date, direction, amount, currency, description, status, raw_payload_hash)
                VALUES (:tx, :f, :cid, :pid, :fa, 'bank_statement', 'FH-9910', 'imp-beacon-9910', '2026-12-08', 'credit', :amt, 'USD', 'Wire transfer receipt', 'posted', :h)
                """
            ),
            {"tx": tx_b, "f": firm_b, "cid": client_b, "pid": period_b, "fa": fin_b, "amt": Decimal("19450.2500"), "h": sample_sha},
        )
        s.execute(
            text(
                """
                INSERT INTO exceptions (id, firm_id, client_id, period_id, financial_account_id, transaction_id, exception_ref, title, flagged_reason, required_action, classification, severity, materiality, impact_amount, currency, status, assignee_membership_id)
                VALUES (:eid, :f, :cid, :pid, :fa, :tx, 'EX-9001', 'Unmatched wire receipt', 'Wire missing remittance reference', 'Confirm customer remittance', 'system_anomaly', 'medium', 'standard', :amt, 'USD', 'open', :m1)
                """
            ),
            {"eid": exc_b, "f": firm_b, "cid": client_b, "pid": period_b, "fa": fin_b, "tx": tx_b, "amt": Decimal("19450.2500"), "m1": mem_b_admin},
        )

    return SeededTenants(
        firm_a_id=firm_a,
        firm_b_id=firm_b,
        admin_user_a_id=user_a_admin,
        preparer_user_a_id=user_a_prep,
        admin_membership_a_id=mem_a_admin,
        preparer_membership_a_id=mem_a_prep,
        admin_membership_b_id=mem_b_admin,
        client_a_id=client_a,
        client_b_id=client_b,
        period_a_id=period_a,
        period_b_id=period_b,
        coa_a_id=coa_a,
        coa_b_id=coa_b,
        fin_acc_a_id=fin_a,
        fin_acc_b_id=fin_b,
        tx_a_id=tx_a,
        tx_b_id=tx_b,
        exc_a_id=exc_a,
        exc_b_id=exc_b,
        retention_a_id=ret_a,
        doc_a_id=doc_a,
    )
