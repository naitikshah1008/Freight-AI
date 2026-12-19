"""A small job queue on Postgres, in the spirit of Rails' GoodJob/Solid Queue.

Why Postgres and not Redis/Sidekiq: the job is inserted in the same transaction as the email.
Either both are saved or neither is, so there is no "email saved but job lost" (or the reverse)
when something crashes in between.

Lifecycle:
    queued --claim--> running --complete--> done
                         |
                         +--fail--> queued again (after a backoff), or failed after max_attempts

If a worker dies mid-job, the job stays "running". Once its lease expires, another worker
reclaims it. That means a job can run more than once (at-least-once delivery), so handlers
must be idempotent.
"""

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, text, update
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Job


@dataclass(frozen=True)
class ClaimedJob:
    id: int
    tenant_id: uuid.UUID
    email_id: uuid.UUID
    kind: str
    attempts: int
    max_attempts: int


def enqueue(session: Session, tenant_id: uuid.UUID, email_id: uuid.UUID, kind: str) -> None:
    """Add a job to the session's current transaction (it commits with the caller's work)."""
    session.add(Job(tenant_id=tenant_id, email_id=email_id, kind=kind))


# FOR UPDATE SKIP LOCKED: if another worker is claiming a row right now, skip it instead of
# waiting. Many workers can poll the same table without blocking each other or double-claiming.
_CLAIM_SQL = text(
    """
    UPDATE jobs
    SET status = 'running', attempts = attempts + 1, locked_at = now(), updated_at = now()
    WHERE id = (
        SELECT id FROM jobs
        WHERE (status = 'queued' AND run_after <= now())
           OR (status = 'running' AND locked_at < now() - make_interval(secs => :lease_seconds))
        ORDER BY run_after, id
        LIMIT 1
        FOR UPDATE SKIP LOCKED
    )
    RETURNING id, tenant_id, email_id, kind, attempts, max_attempts
    """
)


def claim(session: Session) -> ClaimedJob | None:
    """Take the next ready job, mark it running, and commit. Returns None if the queue is empty."""
    row = session.execute(_CLAIM_SQL, {"lease_seconds": settings.job_lease_seconds}).one_or_none()
    session.commit()
    return ClaimedJob(**row._mapping) if row else None


def complete(session: Session, job_id: int) -> None:
    """Mark a job done. Call inside the handler's final transaction so both commit together."""
    session.execute(update(Job).where(Job.id == job_id).values(status="done", locked_at=None))


def fail(session: Session, job: ClaimedJob, error: str) -> bool:
    """Record a failure and commit. Returns True if the job will be retried."""
    retry = job.attempts < job.max_attempts
    if retry:
        delay = settings.job_retry_base_seconds * 2 ** (job.attempts - 1)  # 5s, 10s, 20s, ...
        values = {"status": "queued", "run_after": func.now() + timedelta(seconds=delay)}
    else:
        values = {"status": "failed"}
    session.execute(
        update(Job).where(Job.id == job.id).values(locked_at=None, last_error=error[:2000], **values)
    )
    session.commit()
    return retry
