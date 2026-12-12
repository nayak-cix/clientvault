"""Idempotent background job interface backed by Phase 1 background_jobs table."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import redact_string
from app.db.models.governance import BackgroundJob
from app.db.session import tenant_session

from .retry import RetryPolicy

logger = logging.getLogger("clientvault.workers")


class JobHandler(Protocol):
    """Protocol implemented by domain job handlers in Phase 3+."""

    job_type: str

    def handle(self, job: BackgroundJob, session: Session) -> dict[str, Any] | None: ...


@dataclass(frozen=True)
class JobExecutionResult:
    """Outcome summary returned by BackgroundJobDispatcher."""

    job_id: uuid.UUID
    status: str
    attempt_count: int
    idempotent_replay: bool
    next_retry_delay_seconds: float | None = None
    error_summary: str | None = None


class BackgroundJobDispatcher:
    """Enqueues and executes tenant-scoped background jobs with idempotency and retry tracking."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        retry_policy: RetryPolicy | None = None,
        worker_id: str = "local-worker-1",
    ) -> None:
        self._session_factory = session_factory
        self._retry_policy = retry_policy or RetryPolicy()
        self._worker_id = worker_id

    def enqueue(
        self,
        *,
        firm_id: uuid.UUID,
        job_type: str,
        idempotency_key: str,
        payload_metadata: dict[str, Any] | None = None,
        max_attempts: int | None = None,
    ) -> tuple[BackgroundJob, bool]:
        """Register a job idempotently within a tenant_session().

        Returns (job, created_new). If (firm_id, idempotency_key) already exists,
        returns the existing record with created_new=False.
        """
        effective_max = (
            max_attempts if max_attempts is not None else self._retry_policy.max_attempts
        )
        try:
            with tenant_session(self._session_factory, firm_id) as session:
                existing = session.execute(
                    select(BackgroundJob).where(
                        BackgroundJob.firm_id == firm_id,
                        BackgroundJob.idempotency_key == idempotency_key,
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    return existing, False

                job = BackgroundJob(
                    firm_id=firm_id,
                    job_type=job_type,
                    idempotency_key=idempotency_key,
                    status="queued",
                    payload_metadata=payload_metadata or {},
                    attempt_count=0,
                    max_attempts=effective_max,
                )
                session.add(job)
                session.flush()
                return job, True
        except IntegrityError:
            with tenant_session(self._session_factory, firm_id) as retry_session:
                winner = retry_session.execute(
                    select(BackgroundJob).where(
                        BackgroundJob.firm_id == firm_id,
                        BackgroundJob.idempotency_key == idempotency_key,
                    )
                ).scalar_one()
                return winner, False

    def execute(
        self,
        *,
        firm_id: uuid.UUID,
        job_id: uuid.UUID,
        handler: JobHandler,
    ) -> JobExecutionResult:
        """Execute a queued/failed job inside tenant_session() with retry/dead-letter transitions."""
        now = datetime.now(timezone.utc)
        with tenant_session(self._session_factory, firm_id) as session:
            job = session.execute(
                select(BackgroundJob)
                .where(BackgroundJob.firm_id == firm_id, BackgroundJob.id == job_id)
                .with_for_update()
            ).scalar_one()

            if job.status == "succeeded":
                return JobExecutionResult(
                    job_id=job.id,
                    status=job.status,
                    attempt_count=job.attempt_count,
                    idempotent_replay=True,
                )

            if job.status == "dead_letter":
                return JobExecutionResult(
                    job_id=job.id,
                    status=job.status,
                    attempt_count=job.attempt_count,
                    idempotent_replay=False,
                    error_summary=job.error_summary,
                )

            job.status = "running"
            job.locked_by = self._worker_id
            job.locked_at = now
            job.started_at = now
            job.attempt_count += 1

            try:
                with session.begin_nested():
                    handler.handle(job, session)
                job.status = "succeeded"
                job.finished_at = datetime.now(timezone.utc)
                job.error_summary = None
                job.locked_by = None
                job.locked_at = None
                return JobExecutionResult(
                    job_id=job.id,
                    status=job.status,
                    attempt_count=job.attempt_count,
                    idempotent_replay=False,
                )
            except Exception as exc:
                safe_error = redact_string(f"{type(exc).__name__}: {exc}")[:500]
                policy = RetryPolicy(
                    max_attempts=job.max_attempts,
                    base_backoff_seconds=self._retry_policy.base_backoff_seconds,
                    max_backoff_seconds=self._retry_policy.max_backoff_seconds,
                )
                job.error_summary = safe_error
                job.finished_at = datetime.now(timezone.utc)
                job.locked_by = None
                job.locked_at = None

                if policy.should_retry(job.attempt_count):
                    job.status = "failed"
                    delay = policy.delay_for_attempt(job.attempt_count)
                else:
                    job.status = "dead_letter"
                    delay = None

                logger.warning(
                    "Background job %s transition -> %s (attempt %s/%s)",
                    job.id,
                    job.status,
                    job.attempt_count,
                    job.max_attempts,
                )
                return JobExecutionResult(
                    job_id=job.id,
                    status=job.status,
                    attempt_count=job.attempt_count,
                    idempotent_replay=False,
                    next_retry_delay_seconds=delay,
                    error_summary=safe_error,
                )
