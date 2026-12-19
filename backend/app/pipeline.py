"""What the worker does with each email.

Step 3 stub: it moves the email through the status flow and stops at needs_review.
Step 4 replaces the middle with the LLM: triage -> extract load details -> draft a reply.
"""

from sqlalchemy.orm import Session

from app import audit
from app.models import Email
from app.queue import ClaimedJob

# Only these statuses still need processing. Anything else means a previous run already
# finished this email, so a re-delivered job is a harmless no-op (handlers must be idempotent).
_UNPROCESSED = ("received", "processing")


def process_email(session: Session, job: ClaimedJob) -> None:
    """Handler for "process_email" jobs. Runs in a session bound to job.tenant_id.

    The caller commits after this returns, together with marking the job done.
    """
    email = session.get(Email, job.email_id)
    if email is None:
        raise LookupError(f"email {job.email_id} not found for tenant {job.tenant_id}")
    if email.status not in _UNPROCESSED:
        return

    # Commit this on its own so the inbox shows "processing" while the slow AI work runs,
    # and so no transaction stays open during it.
    email.status = "processing"
    session.commit()

    # --- Step 4: LLM triage, extraction and drafting go here ---------------------------

    email.status = "needs_review"
    email.error = "AI pipeline not enabled yet"
    audit.record(session, job.tenant_id, "email.needs_review", actor="system", email_id=email.id,
                 reason=email.error)


def mark_failed(session: Session, job: ClaimedJob, error: str) -> None:
    """Called when a job has used all its attempts: hand the email to a human."""
    email = session.get(Email, job.email_id)
    if email is not None and email.status in _UNPROCESSED:
        email.status = "failed"
        email.error = error[:2000]
    audit.record(session, job.tenant_id, "email.failed", actor="system", email_id=job.email_id,
                 error=error[:500], attempts=job.attempts)
    session.commit()
