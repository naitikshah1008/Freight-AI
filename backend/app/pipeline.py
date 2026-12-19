"""What the worker does with each email: analyze it, save the load details, draft a reply.

    received -> processing -> awaiting_approval   (draft ready for a human)
                           -> needs_review        (no safe draft: injection, not freight, bad AI output)
                           -> failed              (the job ran out of retries, e.g. Ollama was down)

No database transaction is held open while the model runs. The handler commits "processing",
calls the LLM with no transaction open, then writes every result in one final transaction
that the worker commits together with marking the job done.
"""

import logging
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app import agent, audit
from app.config import settings
from app.llm import LLMOutputError, get_llm
from app.models import Draft, Email, LoadDetails, Tenant
from app.queue import ClaimedJob

log = logging.getLogger("freight.pipeline")

# Only these statuses still need processing. Anything else means a previous run already
# finished this email, so a re-delivered job is a harmless no-op (handlers must be idempotent).
_UNPROCESSED = ("received", "processing")
# Statuses an email can be in while a job for it is still running (processing or sending).
_IN_FLIGHT = (*_UNPROCESSED, "approved")


def business_today() -> date:
    """Today where the brokerage operates, so "tomorrow" doesn't shift at midnight UTC."""
    return datetime.now(ZoneInfo(settings.business_timezone)).date()


def process_email(session: Session, job: ClaimedJob) -> None:
    """Handler for "process_email" jobs. Runs in a session bound to job.tenant_id."""
    email = session.get(Email, job.email_id)
    if email is None:
        raise LookupError(f"email {job.email_id} not found for tenant {job.tenant_id}")
    if email.status not in _UNPROCESSED:
        return
    tenant_name = session.get(Tenant, job.tenant_id).name

    # Commit on its own: the inbox shows "processing", and no transaction stays open during the LLM calls.
    email.status = "processing"
    session.commit()

    llm = get_llm()
    message = {"tenant": tenant_name, "subject": email.subject, "sender": email.from_address, "body": email.body}
    try:
        result = agent.analyze(llm, **message, today=business_today())
    except LLMOutputError as exc:
        _needs_review(session, email, f"AI could not analyze this email: {exc}")
        return

    a = result.analysis
    email.category = a.category
    audit.record(
        session, job.tenant_id, "email.analyzed", actor="ai", email_id=email.id,
        model=llm.model, category=a.category, summary=a.summary, warnings=result.warnings,
        injection=result.injection,
    )
    if a.category != "other":
        session.add(LoadDetails(
            email_id=email.id, tenant_id=job.tenant_id,
            origin=a.origin, destination=a.destination, pickup_date=result.pickup_date,
            equipment=a.equipment, weight_lbs=a.weight_lbs,
            rate_usd=Decimal(str(a.rate_usd)) if a.rate_usd is not None else None,
            reference_number=a.reference_number,
            raw=a.model_dump(mode="json") | {"warnings": result.warnings, "model": llm.model},
        ))

    # Decide whether it is safe to draft at all.
    if result.injection:
        _needs_review(session, email, f"Possible prompt injection ({result.injection}). No reply drafted.")
        return
    if a.category == "other":
        _needs_review(session, email, "Not a freight email. No reply drafted.")
        return

    try:
        reply = agent.draft_reply(llm, **message, result=result)
    except LLMOutputError as exc:
        _needs_review(session, email, f"AI could not draft a valid reply: {exc}")
        return

    session.add(Draft(email_id=email.id, tenant_id=job.tenant_id, body=reply, ai_body=reply))
    email.status = "awaiting_approval"
    email.error = None
    audit.record(session, job.tenant_id, "draft.created", actor="ai", email_id=email.id, model=llm.model)


def _needs_review(session: Session, email: Email, reason: str) -> None:
    log.info("email %s needs review: %s", email.id, reason)
    email.status = "needs_review"
    email.error = reason[:2000]
    audit.record(session, email.tenant_id, "email.needs_review", actor="system", email_id=email.id, reason=reason)


def mark_failed(session: Session, job: ClaimedJob, error: str) -> None:
    """Called when a job has used all its attempts: hand the email to a human."""
    email = session.get(Email, job.email_id)
    if email is not None and email.status in _IN_FLIGHT:
        email.status = "failed"
        email.error = error[:2000]
    audit.record(session, job.tenant_id, "email.failed", actor="system", email_id=job.email_id,
                 error=error[:500], attempts=job.attempts)
    session.commit()
