"""PostgreSQL job queue.

``enqueue`` runs in the caller's transaction, so a document and its first job are committed
together. ``claim`` takes one due job with ``FOR UPDATE SKIP LOCKED`` (several workers never
get the same job) and gives it a lease; a job whose lease ran out because its worker died is
claimed again. Failures are retried with capped exponential backoff and jitter; permanent
failures and exhausted retries end as ``dead``.
"""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import Document, DocumentStatus, Job, JobKind, JobStatus


@dataclass(frozen=True)
class Claimed:
    id: uuid.UUID
    kind: JobKind
    document_id: uuid.UUID
    attempt: int
    correlation_id: str


def enqueue(
    db: Session,
    settings: Settings,
    kind: JobKind,
    document_id: uuid.UUID,
    correlation_id: str,
) -> bool:
    """Queue a job unless one of the same kind is already queued or running for the document.
    Returns True when a new job was queued."""
    stmt = (
        insert(Job)
        .values(
            id=uuid.uuid4(),
            kind=kind,
            document_id=document_id,
            status=JobStatus.QUEUED,
            attempts=0,
            max_attempts=settings.worker_max_attempts,
            run_after=datetime.now(UTC),
            correlation_id=correlation_id,
            created_at=datetime.now(UTC),
        )
        .on_conflict_do_nothing(
            index_elements=["document_id", "kind"],
            # Literal SQL, not bound parameters: once psycopg switches to a server-side prepared
            # statement (after five runs on a connection), PostgreSQL cannot match a
            # parameterised predicate to the partial unique index and the insert fails.
            index_where=text("status IN ('queued', 'running')"),
        )
        .returning(Job.id)
    )
    return db.execute(stmt).scalar_one_or_none() is not None


def claim(db: Session, settings: Settings, worker_id: str) -> Claimed | None:
    """Claim the next due job. A job whose worker died (lease expired) after its last allowed
    attempt is not run again: it is marked dead and its document failed."""
    now = datetime.now(UTC)
    while True:
        job = db.scalar(
            select(Job)
            .where(
                or_(
                    (Job.status == JobStatus.QUEUED) & (Job.run_after <= now),
                    (Job.status == JobStatus.RUNNING) & (Job.lease_expires_at < now),
                )
            )
            .order_by(Job.run_after)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job is None:
            return None
        if job.status == JobStatus.RUNNING and job.attempts >= job.max_attempts:
            _give_up_lost(db, job, now)
            continue
        break
    job.status = JobStatus.RUNNING
    job.attempts += 1
    job.locked_by = worker_id[:80]
    job.started_at = now
    job.lease_expires_at = now + timedelta(seconds=settings.worker_lease_s)
    db.flush()
    return Claimed(job.id, job.kind, job.document_id, job.attempts, job.correlation_id)


def _give_up_lost(db: Session, job: Job, now: datetime) -> None:
    job.status = JobStatus.DEAD
    job.finished_at = now
    job.lease_expires_at = None
    job.last_error = "worker lost during the last allowed attempt (lease expired)"
    document = db.get(Document, job.document_id, with_for_update=True)
    if document is not None:
        document.status = DocumentStatus.FAILED
        document.error_code = "worker_lost"
        document.error_message = "Processing stopped repeatedly; see the job history"
    db.flush()


def _owned(db: Session, job_id: uuid.UUID, worker_id: str) -> Job | None:
    """The job, locked, if this worker still holds it. After a lease expiry another worker
    may have claimed the job again; the late result of the first one is then ignored."""
    job = db.get(Job, job_id, with_for_update=True)
    if job is None or job.status != JobStatus.RUNNING or job.locked_by != worker_id[:80]:
        return None
    return job


def complete(db: Session, job_id: uuid.UUID, worker_id: str, duration_ms: int) -> bool:
    job = _owned(db, job_id, worker_id)
    if job is None:
        return False
    job.status = JobStatus.DONE
    job.finished_at = datetime.now(UTC)
    job.duration_ms = duration_ms
    job.lease_expires_at = None
    job.last_error = None
    return True


def backoff_s(settings: Settings, attempt: int) -> float:
    base = settings.worker_backoff_base_s * 2.0 ** max(attempt - 1, 0)
    delay = min(base, settings.worker_backoff_cap_s)
    return delay * random.uniform(0.8, 1.2)  # noqa: S311 - jitter, not security


def fail(
    db: Session,
    settings: Settings,
    job_id: uuid.UUID,
    worker_id: str,
    error: str,
    *,
    permanent: bool,
) -> bool | None:
    """Record a failure. Returns True when the job is dead (no more retries), False when a
    retry is scheduled and None when this worker no longer holds the job."""
    job = _owned(db, job_id, worker_id)
    if job is None:
        return None
    now = datetime.now(UTC)
    job.last_error = error[:300]
    job.lease_expires_at = None
    job.locked_by = None
    if permanent or job.attempts >= job.max_attempts:
        job.status = JobStatus.DEAD
        job.finished_at = now
        return True
    job.status = JobStatus.QUEUED
    job.run_after = now + timedelta(seconds=backoff_s(settings, job.attempts))
    return False
