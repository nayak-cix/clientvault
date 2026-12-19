"""F-02 PostgreSQL concurrency, uniqueness, rollback, and migration tests for audit_events."""

from __future__ import annotations

import os
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.orm import sessionmaker

from app.db.models.governance import AuditEvent, BackgroundJob
from app.db.session import create_db_engine, tenant_session
from app.security.audit import AuditService
from app.workers.jobs import BackgroundJobDispatcher
from app.workers.retry import RetryPolicy
from tests.conftest import BACKEND_DIR, PG_BIN, ClusterUrls


def _create_isolated_firm(session_factory: sessionmaker) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Create an isolated firm, user, and active membership for concurrency tests."""
    firm_id = uuid.uuid4()
    user_id = uuid.uuid4()
    membership_id = uuid.uuid4()
    partner_role = uuid.UUID("10000000-0000-4000-8000-000000000002")
    pw_hash = "$argon2id$v=19$m=65536,t=3,p=4$dGVzdHNhbHQ$dGVzdGhhc2g"

    with tenant_session(session_factory, firm_id) as s:
        s.execute(
            text(
                """
                INSERT INTO firms (id, firm_code, legal_name, base_currency, timezone)
                VALUES (:fid, :fcode, :fname, 'USD', 'UTC')
                """
            ),
            {
                "fid": firm_id,
                "fcode": f"f02-{firm_id.hex[:12]}",
                "fname": f"F02 Test Firm {firm_id.hex[:8]}",
            },
        )
        s.execute(
            text(
                """
                INSERT INTO users (id, email, full_name, password_hash, password_algo, mfa_enabled)
                VALUES (:uid, :email, 'F02 Test User', :pw, 'argon2id', true)
                """
            ),
            {
                "uid": user_id,
                "email": f"f02-{user_id.hex[:12]}@example.test",
                "pw": pw_hash,
            },
        )
        s.execute(
            text(
                """
                INSERT INTO firm_memberships (id, firm_id, user_id, role_id, status)
                VALUES (:mid, :fid, :uid, :rid, 'active')
                """
            ),
            {
                "mid": membership_id,
                "fid": firm_id,
                "uid": user_id,
                "rid": partner_role,
            },
        )
    return firm_id, user_id, membership_id


def test_concurrent_same_firm_audit_appends_produce_single_linear_chain(
    pg_cluster: ClusterUrls,
) -> None:
    engine = create_db_engine(pg_cluster.app_url, pool_size=12, max_overflow=4)
    sf = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    try:
        firm_id, user_id, membership_id = _create_isolated_firm(sf)

        # Wave 1: 8 threads race simultaneously on empty firm (concurrent genesis race)
        # Wave 2: 8 threads race simultaneously with an established chain
        for wave in (1, 2):
            workers = 8
            barrier = threading.Barrier(workers)

            def _append(idx: int) -> str:
                barrier.wait(timeout=10)
                with tenant_session(sf, firm_id) as ts:
                    ev = AuditService.record_firm_audit_event(
                        ts,
                        firm_id=firm_id,
                        actor_user_id=user_id,
                        actor_membership_id=membership_id,
                        actor_role="partner_approver",
                        action=f"f02.wave{wave}.event",
                        entity_type="firm",
                        entity_id=firm_id,
                        new_state_ref={"wave": wave, "worker": idx},
                    )
                    return ev.event_hash

            with ThreadPoolExecutor(max_workers=workers) as pool:
                hashes = [fut.result() for fut in [pool.submit(_append, i) for i in range(workers)]]
            assert len(set(hashes)) == workers

        with tenant_session(sf, firm_id) as ts:
            events = AuditService.verify_firm_audit_chain(ts, firm_id)
            assert len(events) == 16
            genesis_rows = [e for e in events if e.prev_event_hash is None]
            assert len(genesis_rows) == 1
            non_null_prevs = [e.prev_event_hash for e in events if e.prev_event_hash is not None]
            assert len(non_null_prevs) == 15
            assert len(set(non_null_prevs)) == 15
            for idx in range(1, len(events)):
                assert events[idx].occurred_at > events[idx - 1].occurred_at
                assert events[idx].prev_event_hash == events[idx - 1].event_hash
    finally:
        engine.dispose()


def test_advisory_lock_serializes_before_reading_prev_hash(
    pg_cluster: ClusterUrls,
) -> None:
    engine = create_db_engine(pg_cluster.app_url, pool_size=4, max_overflow=2)
    sf = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    try:
        firm_id, user_id, membership_id = _create_isolated_firm(sf)
        tx1_appended = threading.Event()
        tx2_entering = threading.Event()
        timings: dict[str, float] = {}
        results: dict[str, tuple[str | None, str]] = {}

        def _tx1() -> None:
            with tenant_session(sf, firm_id) as ts:
                ev1 = AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=user_id,
                    actor_membership_id=membership_id,
                    actor_role="partner_approver",
                    action="f02.serial.first",
                    entity_type="firm",
                    entity_id=firm_id,
                )
                results["tx1"] = (ev1.prev_event_hash, ev1.event_hash)
                tx1_appended.set()
                tx2_entering.wait(timeout=5)
                # Hold the transaction open briefly so tx2 must wait on pg_advisory_xact_lock
                time.sleep(0.15)
                timings["tx1_pre_commit"] = time.monotonic()
            timings["tx1_committed"] = time.monotonic()

        def _tx2() -> None:
            tx1_appended.wait(timeout=5)
            tx2_entering.set()
            with tenant_session(sf, firm_id) as ts:
                ev2 = AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=user_id,
                    actor_membership_id=membership_id,
                    actor_role="partner_approver",
                    action="f02.serial.second",
                    entity_type="firm",
                    entity_id=firm_id,
                )
                results["tx2"] = (ev2.prev_event_hash, ev2.event_hash)
                timings["tx2_inserted"] = time.monotonic()

        t1 = threading.Thread(target=_tx1)
        t2 = threading.Thread(target=_tx2)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        assert timings["tx2_inserted"] >= timings["tx1_pre_commit"]
        assert results["tx1"][0] is None
        assert results["tx2"][0] == results["tx1"][1]

        with tenant_session(sf, firm_id) as ts:
            events = AuditService.verify_firm_audit_chain(ts, firm_id)
            assert len(events) == 2
    finally:
        engine.dispose()


def test_db_unique_indexes_block_duplicate_genesis_and_forked_predecessor(
    app_session_factory,
) -> None:
    firm_a, user_a, mem_a = _create_isolated_firm(app_session_factory)
    firm_b, user_b, mem_b = _create_isolated_firm(app_session_factory)

    with tenant_session(app_session_factory, firm_a) as ts:
        genesis = AuditService.record_firm_audit_event(
            ts,
            firm_id=firm_a,
            actor_user_id=user_a,
            actor_membership_id=mem_a,
            actor_role="partner_approver",
            action="f02.genesis",
            entity_type="firm",
            entity_id=firm_a,
        )
        genesis_hash = genesis.event_hash

    # Direct SQL attempt to insert a second genesis event (prev_event_hash IS NULL) must fail
    with pytest.raises(IntegrityError) as exc_genesis:
        with tenant_session(app_session_factory, firm_a) as ts:
            ts.execute(
                text(
                    """
                    INSERT INTO audit_events
                      (id, firm_id, actor_user_id, actor_membership_id, actor_role, action,
                       entity_type, entity_id, correlation_id, prev_event_hash, event_hash)
                    VALUES
                      (:id, :f, :u, :m, 'partner_approver', 'f02.dup_genesis',
                       'firm', :f, :corr, NULL, :ehash)
                    """
                ),
                {
                    "id": uuid.uuid4(),
                    "f": firm_a,
                    "u": user_a,
                    "m": mem_a,
                    "corr": uuid.uuid4(),
                    "ehash": "1" * 64,
                },
            )
    assert "uq_audit_events_firm_genesis" in str(exc_genesis.value)

    # Normal successor succeeds
    with tenant_session(app_session_factory, firm_a) as ts:
        AuditService.record_firm_audit_event(
            ts,
            firm_id=firm_a,
            actor_user_id=user_a,
            actor_membership_id=mem_a,
            actor_role="partner_approver",
            action="f02.second",
            entity_type="firm",
            entity_id=firm_a,
        )

    # Direct SQL attempt to insert a forked successor referencing genesis_hash must fail
    with pytest.raises(IntegrityError) as exc_fork:
        with tenant_session(app_session_factory, firm_a) as ts:
            ts.execute(
                text(
                    """
                    INSERT INTO audit_events
                      (id, firm_id, actor_user_id, actor_membership_id, actor_role, action,
                       entity_type, entity_id, correlation_id, prev_event_hash, event_hash)
                    VALUES
                      (:id, :f, :u, :m, 'partner_approver', 'f02.fork',
                       'firm', :f, :corr, :prev, :ehash)
                    """
                ),
                {
                    "id": uuid.uuid4(),
                    "f": firm_a,
                    "u": user_a,
                    "m": mem_a,
                    "corr": uuid.uuid4(),
                    "prev": genesis_hash,
                    "ehash": "2" * 64,
                },
            )
    assert "uq_audit_events_firm_prev_hash" in str(exc_fork.value)

    # Another firm can still create its own genesis event independently
    with tenant_session(app_session_factory, firm_b) as ts:
        b_gen = AuditService.record_firm_audit_event(
            ts,
            firm_id=firm_b,
            actor_user_id=user_b,
            actor_membership_id=mem_b,
            actor_role="partner_approver",
            action="f02.firm_b.genesis",
            entity_type="firm",
            entity_id=firm_b,
        )
        assert b_gen.prev_event_hash is None

    with tenant_session(app_session_factory, firm_a) as ts:
        assert len(AuditService.verify_firm_audit_chain(ts, firm_a)) == 2
    with tenant_session(app_session_factory, firm_b) as ts:
        assert len(AuditService.verify_firm_audit_chain(ts, firm_b)) == 1


def test_concurrent_appends_for_different_firms_do_not_block(
    pg_cluster: ClusterUrls,
) -> None:
    engine = create_db_engine(pg_cluster.app_url, pool_size=4, max_overflow=2)
    sf = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    try:
        firm_a, user_a, mem_a = _create_isolated_firm(sf)
        firm_b, user_b, mem_b = _create_isolated_firm(sf)

        firm_a_locked = threading.Event()
        firm_b_committed = threading.Event()
        errors: list[Exception] = []

        def _hold_firm_a() -> None:
            try:
                with tenant_session(sf, firm_a) as ts:
                    AuditService.record_firm_audit_event(
                        ts,
                        firm_id=firm_a,
                        actor_user_id=user_a,
                        actor_membership_id=mem_a,
                        actor_role="partner_approver",
                        action="f02.firm_a.held",
                        entity_type="firm",
                        entity_id=firm_a,
                    )
                    firm_a_locked.set()
                    if not firm_b_committed.wait(timeout=5):
                        raise TimeoutError("Firm B was blocked by Firm A lock")
            except Exception as exc:
                errors.append(exc)

        t_a = threading.Thread(target=_hold_firm_a)
        t_a.start()
        assert firm_a_locked.wait(timeout=5)

        # Firm B must complete and commit immediately while Firm A holds its advisory lock
        with tenant_session(sf, firm_b) as ts:
            ev_b = AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_b,
                actor_user_id=user_b,
                actor_membership_id=mem_b,
                actor_role="partner_approver",
                action="f02.firm_b.unblocked",
                entity_type="firm",
                entity_id=firm_b,
            )
            assert ev_b.prev_event_hash is None
        firm_b_committed.set()
        t_a.join(timeout=10)
        assert errors == []

        with tenant_session(sf, firm_a) as ts:
            assert len(AuditService.verify_firm_audit_chain(ts, firm_a)) == 1
        with tenant_session(sf, firm_b) as ts:
            assert len(AuditService.verify_firm_audit_chain(ts, firm_b)) == 1
    finally:
        engine.dispose()


def test_rollback_savepoint_and_alternate_append_paths(
    pg_cluster: ClusterUrls,
) -> None:
    engine = create_db_engine(pg_cluster.app_url, pool_size=8, max_overflow=4)
    sf = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    try:
        firm_id, user_id, mem_id = _create_isolated_firm(sf)

        # 1. Multiple appends in the SAME transaction link linearly
        with tenant_session(sf, firm_id) as ts:
            e1 = AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=user_id,
                actor_membership_id=mem_id,
                actor_role="partner_approver",
                action="f02.same_tx.1",
                entity_type="firm",
                entity_id=firm_id,
            )
            e2 = AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=user_id,
                actor_membership_id=mem_id,
                actor_role="partner_approver",
                action="f02.same_tx.2",
                entity_type="firm",
                entity_id=firm_id,
            )
            assert e2.prev_event_hash == e1.event_hash
            assert e2.occurred_at > e1.occurred_at

        # 2. Failed transaction rolls back cleanly without partial chain state
        with pytest.raises(RuntimeError, match="abort_after_audit"):
            with tenant_session(sf, firm_id) as ts:
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=user_id,
                    actor_membership_id=mem_id,
                    actor_role="partner_approver",
                    action="f02.rolled_back",
                    entity_type="firm",
                    entity_id=firm_id,
                )
                raise RuntimeError("abort_after_audit")

        with tenant_session(sf, firm_id) as ts:
            events = AuditService.verify_firm_audit_chain(ts, firm_id)
            assert [e.action for e in events] == ["f02.same_tx.1", "f02.same_tx.2"]

        # 3. Alternate path: BackgroundJobDispatcher.execute (savepoint-wrapped handler)
        dispatcher = BackgroundJobDispatcher(
            sf, retry_policy=RetryPolicy(max_attempts=2, base_backoff_seconds=1.0)
        )

        class _FailingAuditHandler:
            job_type = "f02_failing_job"

            def handle(self, job: BackgroundJob, session) -> dict | None:
                AuditService.record_firm_audit_event(
                    session,
                    firm_id=job.firm_id,
                    actor_user_id=user_id,
                    actor_membership_id=mem_id,
                    actor_role="partner_approver",
                    action="f02.job.failed_savepoint",
                    entity_type="background_job",
                    entity_id=job.id,
                )
                raise RuntimeError("job handler failure")

        fail_job, _ = dispatcher.enqueue(
            firm_id=firm_id,
            job_type="f02_failing_job",
            idempotency_key=f"fail-{uuid.uuid4()}",
        )
        fail_res = dispatcher.execute(
            firm_id=firm_id, job_id=fail_job.id, handler=_FailingAuditHandler()
        )
        assert fail_res.status == "failed"

        # Savepoint rolled back the audit event; chain still has only the 2 prior events
        with tenant_session(sf, firm_id) as ts:
            events = AuditService.verify_firm_audit_chain(ts, firm_id)
            assert [e.action for e in events] == ["f02.same_tx.1", "f02.same_tx.2"]

        # Concurrent background job executions for the same firm serialize cleanly
        job_ids = [
            dispatcher.enqueue(
                firm_id=firm_id,
                job_type="f02_ok_job",
                idempotency_key=f"ok-{i}-{uuid.uuid4()}",
            )[0].id
            for i in range(6)
        ]
        barrier = threading.Barrier(len(job_ids))

        class _SuccessAuditHandler:
            job_type = "f02_ok_job"

            def handle(self, job: BackgroundJob, session) -> dict | None:
                barrier.wait(timeout=10)
                AuditService.record_firm_audit_event(
                    session,
                    firm_id=job.firm_id,
                    actor_user_id=user_id,
                    actor_membership_id=mem_id,
                    actor_role="partner_approver",
                    action="f02.job.succeeded",
                    entity_type="background_job",
                    entity_id=job.id,
                    new_state_ref={"job_id": str(job.id)},
                )
                return {"ok": True}

        with ThreadPoolExecutor(max_workers=len(job_ids)) as pool:
            res_list = [
                fut.result()
                for fut in [
                    pool.submit(
                        dispatcher.execute,
                        firm_id=firm_id,
                        job_id=jid,
                        handler=_SuccessAuditHandler(),
                    )
                    for jid in job_ids
                ]
            ]
        assert all(r.status == "succeeded" for r in res_list)

        with tenant_session(sf, firm_id) as ts:
            events = AuditService.verify_firm_audit_chain(ts, firm_id)
            assert len(events) == 8

        # 4. Savepoint retry recovery if an uncoordinated direct writer commits a row mid-flight
        orig_get_latest = AuditService._get_latest_firm_event
        calls = {"n": 0}

        def _simulate_stale_tip_once(session, fid):
            calls["n"] += 1
            if calls["n"] == 1:
                # Return a known prior (non-tip) hash once to force a UniqueViolation on flush
                return events[0].event_hash, events[0].occurred_at
            return orig_get_latest(session, fid)

        AuditService._get_latest_firm_event = staticmethod(_simulate_stale_tip_once)
        try:
            with tenant_session(sf, firm_id) as ts:
                recovered = AuditService.record_firm_audit_event(
                    ts,
                    firm_id=firm_id,
                    actor_user_id=user_id,
                    actor_membership_id=mem_id,
                    actor_role="partner_approver",
                    action="f02.retry_recovered",
                    entity_type="firm",
                    entity_id=firm_id,
                )
                assert recovered.prev_event_hash == events[-1].event_hash
        finally:
            AuditService._get_latest_firm_event = staticmethod(orig_get_latest)

        with tenant_session(sf, firm_id) as ts:
            final_events = AuditService.verify_firm_audit_chain(ts, firm_id)
            assert len(final_events) == 9
            assert final_events[-1].action == "f02.retry_recovered"
    finally:
        engine.dispose()


def test_audit_immutability_and_tenant_isolation_preserved(
    pg_cluster: ClusterUrls,
    app_session_factory,
) -> None:
    firm_a, user_a, mem_a = _create_isolated_firm(app_session_factory)
    firm_b, _, _ = _create_isolated_firm(app_session_factory)

    with tenant_session(app_session_factory, firm_a) as ts:
        ev = AuditService.record_firm_audit_event(
            ts,
            firm_id=firm_a,
            actor_user_id=user_a,
            actor_membership_id=mem_a,
            actor_role="partner_approver",
            action="f02.immutable_check",
            entity_type="firm",
            entity_id=firm_a,
        )
        ev_id = ev.id

    # Tenant isolation: Firm B cannot read Firm A's audit events or insert under Firm A's firm_id
    with tenant_session(app_session_factory, firm_b) as ts_b:
        assert (
            ts_b.execute(
                text("SELECT count(*) FROM audit_events WHERE id = :id"),
                {"id": ev_id},
            ).scalar_one()
            == 0
        )
        with pytest.raises(ProgrammingError):
            ts_b.execute(
                text(
                    """
                    INSERT INTO audit_events
                      (id, firm_id, actor_user_id, actor_membership_id, actor_role, action,
                       entity_type, entity_id, correlation_id, event_hash)
                    VALUES
                      (:id, :fa, :u, :m, 'partner_approver', 'f02.cross_tenant',
                       'firm', :fa, :corr, :ehash)
                    """
                ),
                {
                    "id": uuid.uuid4(),
                    "fa": firm_a,
                    "u": user_a,
                    "m": mem_a,
                    "corr": uuid.uuid4(),
                    "ehash": "3" * 64,
                },
            )

    # Append-only immutability: UPDATE and DELETE remain blocked for app role and superuser
    with pytest.raises(ProgrammingError):
        with tenant_session(app_session_factory, firm_a) as ts:
            ts.execute(
                text("UPDATE audit_events SET action = 'tampered' WHERE id = :id"),
                {"id": ev_id},
            )

    super_url = f"postgresql+psycopg://postgres@127.0.0.1:{pg_cluster.port}/{pg_cluster.db_name}"
    super_eng = create_engine(super_url, future=True)
    try:
        with pytest.raises(DBAPIError, match="append-only and immutable"):
            with super_eng.begin() as conn:
                conn.execute(
                    text("DELETE FROM audit_events WHERE id = :id"),
                    {"id": ev_id},
                )
    finally:
        super_eng.dispose()


def test_migration_0006_upgrade_downgrade_and_fork_preflight_guard(
    pg_cluster: ClusterUrls,
) -> None:
    psql = PG_BIN / "psql"
    db_name = f"clientvault_f02_mig_{uuid.uuid4().hex[:8]}"
    subprocess.run(
        [
            str(psql),
            "-h", "127.0.0.1", "-p", str(pg_cluster.port),
            "-U", "postgres", "-d", "postgres",
            "-c", f"CREATE DATABASE {db_name} OWNER clientvault_migrator;",
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            str(psql),
            "-h", "127.0.0.1", "-p", str(pg_cluster.port),
            "-U", "postgres", "-d", db_name,
            "-c", "ALTER USER clientvault_migrator WITH SUPERUSER;",
        ],
        check=True,
        capture_output=True,
    )

    mig_url = f"postgresql+psycopg://clientvault_migrator:migrator_test_pw@127.0.0.1:{pg_cluster.port}/{db_name}"
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    old_url = os.environ.get("CLIENTVAULT_MIGRATOR_DATABASE_URL")
    os.environ["CLIENTVAULT_MIGRATOR_DATABASE_URL"] = mig_url
    try:
        # 1. Upgrade to 20261212_0005 and verify pre-flight blocks forked data without deleting it
        command.upgrade(cfg, "20261212_0005")
        eng = create_engine(mig_url, future=True)
        try:
            firm_id = uuid.uuid4()
            with eng.begin() as conn:
                conn.execute(
                    text("SELECT set_config('app.current_firm_id', :f, true)"),
                    {"f": str(firm_id)},
                )
                conn.execute(
                    text(
                        """
                        INSERT INTO firms (id, firm_code, legal_name, base_currency, timezone)
                        VALUES (:f, :code, 'Fork Guard Firm', 'USD', 'UTC')
                        """
                    ),
                    {"f": firm_id, "code": f"fg-{firm_id.hex[:10]}"},
                )
                for suffix in ("a", "b"):
                    conn.execute(
                        text(
                            """
                            INSERT INTO audit_events
                              (id, firm_id, actor_role, action, entity_type, entity_id,
                               correlation_id, prev_event_hash, event_hash)
                            VALUES
                              (:id, :f, 'system', :act, 'firm', :f, :corr, :prev, :eh)
                            """
                        ),
                        {
                            "id": uuid.uuid4(),
                            "f": firm_id,
                            "act": f"fork.{suffix}",
                            "corr": uuid.uuid4(),
                            "prev": "a" * 64,
                            "eh": (suffix * 64),
                        },
                    )

            with pytest.raises(DBAPIError, match="uq_audit_events_firm_prev_hash"):
                command.upgrade(cfg, "20261215_0006")

            # Forked audit records must NOT be deleted or rewritten
            with eng.begin() as conn:
                conn.execute(
                    text("SELECT set_config('app.current_firm_id', :f, true)"),
                    {"f": str(firm_id)},
                )
                cnt = conn.execute(
                    text("SELECT count(*) FROM audit_events WHERE firm_id = :f"),
                    {"f": firm_id},
                ).scalar_one()
                assert cnt == 2
        finally:
            eng.dispose()

        # 2. Clean DB upgrade -> downgrade -> re-upgrade cycle for 20261215_0006
        clean_db = f"{db_name}_clean"
        subprocess.run(
            [
                str(psql),
                "-h", "127.0.0.1", "-p", str(pg_cluster.port),
                "-U", "postgres", "-d", "postgres",
                "-c", f"CREATE DATABASE {clean_db} OWNER clientvault_migrator;",
            ],
            check=True,
            capture_output=True,
        )
        clean_url = f"postgresql+psycopg://clientvault_migrator:migrator_test_pw@127.0.0.1:{pg_cluster.port}/{clean_db}"
        os.environ["CLIENTVAULT_MIGRATOR_DATABASE_URL"] = clean_url
        command.upgrade(cfg, "head")

        clean_eng = create_engine(clean_url, future=True)
        try:
            with clean_eng.connect() as conn:
                idx_names = set(
                    conn.execute(
                        text(
                            "SELECT indexname FROM pg_indexes WHERE tablename = 'audit_events'"
                        )
                    ).scalars().all()
                )
                assert {
                    "uq_audit_events_firm_prev_hash",
                    "uq_audit_events_firm_genesis",
                }.issubset(idx_names)

            command.downgrade(cfg, "20261212_0005")
            with clean_eng.connect() as conn:
                idx_after_down = set(
                    conn.execute(
                        text(
                            "SELECT indexname FROM pg_indexes WHERE tablename = 'audit_events'"
                        )
                    ).scalars().all()
                )
                assert "uq_audit_events_firm_prev_hash" not in idx_after_down
                assert "uq_audit_events_firm_genesis" not in idx_after_down

            command.upgrade(cfg, "head")
            with clean_eng.connect() as conn:
                idx_after_up = set(
                    conn.execute(
                        text(
                            "SELECT indexname FROM pg_indexes WHERE tablename = 'audit_events'"
                        )
                    ).scalars().all()
                )
                assert {
                    "uq_audit_events_firm_prev_hash",
                    "uq_audit_events_firm_genesis",
                }.issubset(idx_after_up)
        finally:
            clean_eng.dispose()
    finally:
        if old_url is not None:
            os.environ["CLIENTVAULT_MIGRATOR_DATABASE_URL"] = old_url
        else:
            os.environ.pop("CLIENTVAULT_MIGRATOR_DATABASE_URL", None)
        subprocess.run(
            [
                str(psql),
                "-h", "127.0.0.1", "-p", str(pg_cluster.port),
                "-U", "postgres", "-d", "clientvault_test",
                "-c", "ALTER USER clientvault_migrator WITH NOSUPERUSER NOBYPASSRLS;",
            ],
            check=False,
            capture_output=True,
        )


def _insert_raw_audit_row(
    conn,
    *,
    firm_id: uuid.UUID,
    action: str,
    prev_event_hash: str | None,
    event_hash: str,
    event_id: uuid.UUID | None = None,
    occurred_at: datetime | None = None,
) -> uuid.UUID:
    eid = event_id or uuid.uuid4()
    ts = occurred_at or datetime.now(timezone.utc)
    conn.execute(
        text(
            """
            INSERT INTO audit_events
              (id, firm_id, actor_role, action, entity_type, entity_id,
               correlation_id, prev_event_hash, event_hash, occurred_at)
            VALUES
              (:id, :f, 'system', :act, 'firm', :f, :corr, :prev, :eh, :occ)
            """
        ),
        {
            "id": eid,
            "f": firm_id,
            "act": action,
            "corr": uuid.uuid4(),
            "prev": prev_event_hash,
            "eh": event_hash,
            "occ": ts,
        },
    )
    return eid


@pytest.mark.parametrize(
    ("scenario", "expected_mig_error", "expected_verify_error"),
    [
        ("forked_prev_hash", "uq_audit_events_firm_prev_hash", "Forked prev_event_hash"),
        ("duplicate_genesis", "uq_audit_events_firm_genesis", "Duplicate genesis"),
        ("duplicate_event_hash", "duplicate \\(firm_id, event_hash\\)", "Duplicate event_hash"),
        ("missing_genesis", "no genesis event", "no genesis event"),
        ("dangling_missing", "dangling prev_event_hash", "Dangling prev_event_hash"),
        ("dangling_cross_firm", "dangling prev_event_hash", "Dangling prev_event_hash"),
        ("disconnected_cycle", "not reachable from their firm genesis event", "Disconnected audit chain"),
        ("multiple_tips_subchain", "dangling prev_event_hash", "Dangling prev_event_hash"),
    ],
)
def test_migration_0006_preflight_and_verifier_reject_malformed_legacy_graphs(
    pg_cluster: ClusterUrls,
    scenario: str,
    expected_mig_error: str,
    expected_verify_error: str,
) -> None:
    psql = PG_BIN / "psql"
    db_name = f"clientvault_f02_leg_{uuid.uuid4().hex[:8]}"
    subprocess.run(
        [
            str(psql),
            "-h", "127.0.0.1", "-p", str(pg_cluster.port),
            "-U", "postgres", "-d", "postgres",
            "-c", f"CREATE DATABASE {db_name} OWNER clientvault_migrator;",
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            str(psql),
            "-h", "127.0.0.1", "-p", str(pg_cluster.port),
            "-U", "postgres", "-d", db_name,
            "-c", "ALTER USER clientvault_migrator WITH SUPERUSER;",
        ],
        check=True,
        capture_output=True,
    )

    mig_url = f"postgresql+psycopg://clientvault_migrator:migrator_test_pw@127.0.0.1:{pg_cluster.port}/{db_name}"
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    old_url = os.environ.get("CLIENTVAULT_MIGRATOR_DATABASE_URL")
    os.environ["CLIENTVAULT_MIGRATOR_DATABASE_URL"] = mig_url

    try:
        command.upgrade(cfg, "20261212_0005")
        eng = create_engine(mig_url, future=True)
        sf = sessionmaker(bind=eng, expire_on_commit=False, future=True)
        try:
            firm_a = uuid.uuid4()
            firm_b = uuid.uuid4()
            expected_rows_a = 0
            with eng.begin() as conn:
                conn.execute(
                    text("SELECT set_config('app.current_firm_id', :f, true)"),
                    {"f": str(firm_a)},
                )
                conn.execute(
                    text(
                        """
                        INSERT INTO firms (id, firm_code, legal_name, base_currency, timezone)
                        VALUES (:f, :code, 'Legacy Graph Firm A', 'USD', 'UTC')
                        """
                    ),
                    {"f": firm_a, "code": f"lga-{firm_a.hex[:10]}"},
                )
                conn.execute(
                    text("SELECT set_config('app.current_firm_id', :f, true)"),
                    {"f": str(firm_b)},
                )
                conn.execute(
                    text(
                        """
                        INSERT INTO firms (id, firm_code, legal_name, base_currency, timezone)
                        VALUES (:f, :code, 'Legacy Graph Firm B', 'USD', 'UTC')
                        """
                    ),
                    {"f": firm_b, "code": f"lgb-{firm_b.hex[:10]}"},
                )

                conn.execute(
                    text("SELECT set_config('app.current_firm_id', :f, true)"),
                    {"f": str(firm_a)},
                )
                if scenario == "forked_prev_hash":
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="g", prev_event_hash=None, event_hash="a" * 64)
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="f1", prev_event_hash="a" * 64, event_hash="b" * 64)
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="f2", prev_event_hash="a" * 64, event_hash="c" * 64)
                    expected_rows_a = 3
                elif scenario == "duplicate_genesis":
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="g1", prev_event_hash=None, event_hash="a" * 64)
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="g2", prev_event_hash=None, event_hash="b" * 64)
                    expected_rows_a = 2
                elif scenario == "duplicate_event_hash":
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="g", prev_event_hash=None, event_hash="a" * 64)
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="dup", prev_event_hash="a" * 64, event_hash="a" * 64)
                    expected_rows_a = 2
                elif scenario == "missing_genesis":
                    # Cycle without any genesis row
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="c1", prev_event_hash="b" * 64, event_hash="a" * 64)
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="c2", prev_event_hash="a" * 64, event_hash="b" * 64)
                    expected_rows_a = 2
                elif scenario == "dangling_missing":
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="g", prev_event_hash=None, event_hash="a" * 64)
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="d1", prev_event_hash="f" * 64, event_hash="b" * 64)
                    expected_rows_a = 2
                elif scenario == "dangling_cross_firm":
                    conn.execute(
                        text("SELECT set_config('app.current_firm_id', :f, true)"),
                        {"f": str(firm_b)},
                    )
                    _insert_raw_audit_row(conn, firm_id=firm_b, action="bg", prev_event_hash=None, event_hash="9" * 64)
                    conn.execute(
                        text("SELECT set_config('app.current_firm_id', :f, true)"),
                        {"f": str(firm_a)},
                    )
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="ag", prev_event_hash=None, event_hash="a" * 64)
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="cross", prev_event_hash="9" * 64, event_hash="b" * 64)
                    expected_rows_a = 2
                elif scenario == "disconnected_cycle":
                    # Cryptographically valid genesis chain (1 tip) PLUS disconnected cycle (0 tips, 0 dangling, 0 forks)
                    ts_now = datetime.now(timezone.utc)
                    g_hash = AuditService.compute_event_hash(
                        firm_id=firm_a,
                        actor_user_id=None,
                        actor_role="system",
                        action="g",
                        entity_type="firm",
                        entity_id=firm_a,
                        prev_event_hash=None,
                        occurred_at=ts_now,
                        new_state_ref=None,
                    )
                    e1_hash = AuditService.compute_event_hash(
                        firm_id=firm_a,
                        actor_user_id=None,
                        actor_role="system",
                        action="e1",
                        entity_type="firm",
                        entity_id=firm_a,
                        prev_event_hash=g_hash,
                        occurred_at=ts_now,
                        new_state_ref=None,
                    )
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="g", prev_event_hash=None, event_hash=g_hash, occurred_at=ts_now)
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="e1", prev_event_hash=g_hash, event_hash=e1_hash, occurred_at=ts_now)
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="cyc1", prev_event_hash="d" * 64, event_hash="c" * 64)
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="cyc2", prev_event_hash="c" * 64, event_hash="d" * 64)
                    expected_rows_a = 4
                elif scenario == "multiple_tips_subchain":
                    # Valid chain g -> e1 AND detached subchain d1 -> d2 (2 tips: e1 and d2)
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="g", prev_event_hash=None, event_hash="a" * 64)
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="e1", prev_event_hash="a" * 64, event_hash="b" * 64)
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="d1", prev_event_hash="f" * 64, event_hash="c" * 64)
                    _insert_raw_audit_row(conn, firm_id=firm_a, action="d2", prev_event_hash="c" * 64, event_hash="d" * 64)
                    expected_rows_a = 4

            # verify_firm_audit_chain must also reject the malformed graph
            with pytest.raises(ValueError, match=expected_verify_error):
                with tenant_session(sf, firm_a) as ts:
                    AuditService.verify_firm_audit_chain(ts, firm_a)

            # Migration 20261215_0006 must fail without deleting or rewriting any audit rows
            with pytest.raises(DBAPIError, match=expected_mig_error):
                command.upgrade(cfg, "20261215_0006")

            with eng.begin() as conn:
                conn.execute(
                    text("SELECT set_config('app.current_firm_id', :f, true)"),
                    {"f": str(firm_a)},
                )
                cnt = conn.execute(
                    text("SELECT count(*) FROM audit_events WHERE firm_id = :f"),
                    {"f": firm_a},
                ).scalar_one()
                assert cnt == expected_rows_a
        finally:
            eng.dispose()
    finally:
        if old_url is not None:
            os.environ["CLIENTVAULT_MIGRATOR_DATABASE_URL"] = old_url
        else:
            os.environ.pop("CLIENTVAULT_MIGRATOR_DATABASE_URL", None)
        subprocess.run(
            [
                str(psql),
                "-h", "127.0.0.1", "-p", str(pg_cluster.port),
                "-U", "postgres", "-d", "clientvault_test",
                "-c", "ALTER USER clientvault_migrator WITH NOSUPERUSER NOBYPASSRLS;",
            ],
            check=False,
            capture_output=True,
        )


def test_verify_firm_audit_chain_traverses_links_not_occurred_at_and_detects_tampering(
    app_session_factory,
) -> None:
    firm_id, user_id, mem_id = _create_isolated_firm(app_session_factory)
    same_ts = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)
    # Reverse UUID ordering: id1 > id2 > id3 so occurred_at/id sort would reverse the chain
    id1 = uuid.UUID("ffffffff-0000-4000-8000-000000000003")
    id2 = uuid.UUID("ffffffff-0000-4000-8000-000000000002")
    id3 = uuid.UUID("ffffffff-0000-4000-8000-000000000001")

    h1 = AuditService.compute_event_hash(
        firm_id=firm_id,
        actor_user_id=user_id,
        actor_role="partner_approver",
        action="f02.link.1",
        entity_type="firm",
        entity_id=firm_id,
        prev_event_hash=None,
        occurred_at=same_ts,
        new_state_ref=None,
    )
    h2 = AuditService.compute_event_hash(
        firm_id=firm_id,
        actor_user_id=user_id,
        actor_role="partner_approver",
        action="f02.link.2",
        entity_type="firm",
        entity_id=firm_id,
        prev_event_hash=h1,
        occurred_at=same_ts,
        new_state_ref=None,
    )
    h3 = AuditService.compute_event_hash(
        firm_id=firm_id,
        actor_user_id=user_id,
        actor_role="partner_approver",
        action="f02.link.3",
        entity_type="firm",
        entity_id=firm_id,
        prev_event_hash=h2,
        occurred_at=same_ts,
        new_state_ref=None,
    )

    with tenant_session(app_session_factory, firm_id) as ts:
        for eid, act, prev_h, eh in (
            (id1, "f02.link.1", None, h1),
            (id2, "f02.link.2", h1, h2),
            (id3, "f02.link.3", h2, h3),
        ):
            ts.add(
                AuditEvent(
                    id=eid,
                    firm_id=firm_id,
                    actor_user_id=user_id,
                    actor_membership_id=mem_id,
                    actor_role="partner_approver",
                    action=act,
                    entity_type="firm",
                    entity_id=firm_id,
                    evidence_refs=[],
                    correlation_id=uuid.uuid4(),
                    prev_event_hash=prev_h,
                    event_hash=eh,
                    occurred_at=same_ts,
                )
            )

    # verify_firm_audit_chain must follow prev_event_hash -> event_hash regardless of occurred_at/id
    with tenant_session(app_session_factory, firm_id) as ts:
        ordered = AuditService.verify_firm_audit_chain(ts, firm_id)
        assert [e.id for e in ordered] == [id1, id2, id3]

    # Hash mismatch detection on tampered event_hash
    bad_firm, bad_user, bad_mem = _create_isolated_firm(app_session_factory)
    with tenant_session(app_session_factory, bad_firm) as ts:
        ts.add(
            AuditEvent(
                firm_id=bad_firm,
                actor_user_id=bad_user,
                actor_membership_id=bad_mem,
                actor_role="partner_approver",
                action="f02.tampered_hash",
                entity_type="firm",
                entity_id=bad_firm,
                evidence_refs=[],
                correlation_id=uuid.uuid4(),
                prev_event_hash=None,
                event_hash="e" * 64,
                occurred_at=same_ts,
            )
        )
    with pytest.raises(ValueError, match="hash mismatch"):
        with tenant_session(app_session_factory, bad_firm) as ts:
            AuditService.verify_firm_audit_chain(ts, bad_firm)


def test_non_superuser_migration_role_preflight_sees_rls_rows_and_blocks_legacy_forks(
    pg_cluster: ClusterUrls,
) -> None:
    psql = PG_BIN / "psql"
    repo_root = BACKEND_DIR.parent
    init_script = repo_root / "deploy/postgres/init-roles.sh"
    db_malformed = f"clientvault_f02_role_mal_{uuid.uuid4().hex[:8]}"
    db_clean = f"clientvault_f02_role_cln_{uuid.uuid4().hex[:8]}"
    mig_pw = "migrator_test_pw"
    app_pw = "app_test_pw"

    for db_name in (db_malformed, db_clean):
        subprocess.run(
            [
                str(psql),
                "-h", "127.0.0.1", "-p", str(pg_cluster.port),
                "-U", "postgres", "-d", "postgres",
                "-c", f"CREATE DATABASE {db_name};",
            ],
            check=True,
            capture_output=True,
        )
        init_env = os.environ.copy()
        init_env.update(
            {
                "PGHOST": "127.0.0.1",
                "PGPORT": str(pg_cluster.port),
                "POSTGRES_USER": "postgres",
                "POSTGRES_DB": db_name,
                "POSTGRES_MIGRATOR_USER": "clientvault_migrator",
                "POSTGRES_MIGRATOR_PASSWORD": mig_pw,
                "CLIENTVAULT_APP_DB_USER": "clientvault_app",
                "CLIENTVAULT_APP_DB_PASSWORD": app_pw,
            }
        )
        res = subprocess.run(
            ["bash", str(init_script)],
            env=init_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr

    # Ensure clientvault_migrator and clientvault_app remain NOSUPERUSER NOBYPASSRLS
    role_check = subprocess.run(
        [
            str(psql),
            "-h", "127.0.0.1", "-p", str(pg_cluster.port),
            "-U", "postgres", "-d", db_clean,
            "-tAc",
            "SELECT rolname || ':' || rolsuper::text || ':' || rolbypassrls::text "
            "FROM pg_roles WHERE rolname IN ('clientvault_migrator', 'clientvault_app') ORDER BY rolname;",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert [ln.strip() for ln in role_check.stdout.splitlines() if ln.strip()] == [
        "clientvault_app:false:false",
        "clientvault_migrator:false:false",
    ]

    # clientvault_app must NOT be allowed to execute the preflight helper
    app_eng = create_engine(
        f"postgresql+psycopg://clientvault_app:{app_pw}@127.0.0.1:{pg_cluster.port}/{db_clean}",
        future=True,
    )
    try:
        with pytest.raises(ProgrammingError):
            with app_eng.begin() as conn:
                conn.execute(text("SELECT public.cv_verify_audit_chain_preflight()"))
    finally:
        app_eng.dispose()

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    old_url = os.environ.get("CLIENTVAULT_MIGRATOR_DATABASE_URL")

    try:
        # 1. Non-superuser, NOBYPASSRLS migrator runs clean upgrade -> downgrade -> upgrade
        clean_mig_url = f"postgresql+psycopg://clientvault_migrator:{mig_pw}@127.0.0.1:{pg_cluster.port}/{db_clean}"
        os.environ["CLIENTVAULT_MIGRATOR_DATABASE_URL"] = clean_mig_url
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "20261212_0005")
        command.upgrade(cfg, "head")

        # 2. Non-superuser, NOBYPASSRLS migrator detects malformed legacy graph under FORCE RLS
        mal_mig_url = f"postgresql+psycopg://clientvault_migrator:{mig_pw}@127.0.0.1:{pg_cluster.port}/{db_malformed}"
        os.environ["CLIENTVAULT_MIGRATOR_DATABASE_URL"] = mal_mig_url
        command.upgrade(cfg, "20261212_0005")

        mal_app_eng = create_engine(
            f"postgresql+psycopg://clientvault_app:{app_pw}@127.0.0.1:{pg_cluster.port}/{db_malformed}",
            future=True,
        )
        try:
            firm_id = uuid.uuid4()
            with mal_app_eng.begin() as conn:
                conn.execute(
                    text("SELECT set_config('app.current_firm_id', :f, true)"),
                    {"f": str(firm_id)},
                )
                conn.execute(
                    text(
                        """
                        INSERT INTO firms (id, firm_code, legal_name, base_currency, timezone)
                        VALUES (:f, :code, 'Role Preflight Firm', 'USD', 'UTC')
                        """
                    ),
                    {"f": firm_id, "code": f"rp-{firm_id.hex[:10]}"},
                )
                _insert_raw_audit_row(conn, firm_id=firm_id, action="g", prev_event_hash=None, event_hash="a" * 64)
                _insert_raw_audit_row(conn, firm_id=firm_id, action="cyc1", prev_event_hash="d" * 64, event_hash="c" * 64)
                _insert_raw_audit_row(conn, firm_id=firm_id, action="cyc2", prev_event_hash="c" * 64, event_hash="d" * 64)

            with pytest.raises(DBAPIError, match="not reachable from their firm genesis event"):
                command.upgrade(cfg, "20261215_0006")
        finally:
            mal_app_eng.dispose()
    finally:
        if old_url is not None:
            os.environ["CLIENTVAULT_MIGRATOR_DATABASE_URL"] = old_url
        else:
            os.environ.pop("CLIENTVAULT_MIGRATOR_DATABASE_URL", None)
