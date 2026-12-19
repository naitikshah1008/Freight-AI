"""Sending an approved reply, exactly once.

How "exactly once" holds up:
  1. Approval is a conditional UPDATE ... WHERE status = 'pending'. Two clicks, two tabs or two
     dispatchers racing: one wins, the rest get 409. So at most one send job is ever queued.
  2. The send job is queued in the same transaction as the approval: no approval without a job.
  3. The handler does nothing if the draft is already 'sent', so a re-delivered job is harmless.
  4. The one gap no system can close: SMTP accepts the message, then we crash before recording
     it. The retry would send again. To make that duplicate harmless, the Message-ID is derived
     from the draft's send_idempotency_key, so both copies carry the same id and mail clients
     treat them as one message. (With an email API like SendGrid or Postmark, the same key goes
     in their idempotency header and the provider drops the duplicate.)
"""

import logging
import smtplib
from email.message import EmailMessage
from email.utils import formataddr, formatdate

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit
from app.config import settings
from app.models import Draft, Email, Tenant
from app.queue import ClaimedJob

log = logging.getLogger("freight.sending")


def _one_line(value: str) -> str:
    """Header values come from untrusted email; a newline in one could inject extra headers."""
    return " ".join(value.split())


def build_reply(tenant: Tenant, email: Email, draft: Draft) -> EmailMessage:
    subject = _one_line(email.subject)
    msg = EmailMessage()
    msg["From"] = formataddr((f"{tenant.name} Operations", f"{tenant.slug}@{settings.inbound_domain}"))
    msg["To"] = _one_line(email.from_address)
    msg["Subject"] = subject if subject.lower().startswith("re:") else f"Re: {subject}"
    msg["Date"] = formatdate()
    # Same key on every attempt -> same Message-ID -> a duplicate is recognizable as one.
    msg["Message-ID"] = f"<{draft.send_idempotency_key}@{settings.inbound_domain}>"
    # Thread the reply under the sender's original email.
    msg["In-Reply-To"] = _one_line(email.message_id)
    msg["References"] = _one_line(email.message_id)
    msg.set_content(draft.body)
    return msg


def deliver(msg: EmailMessage) -> None:
    """Hand the message to the SMTP server (Mailpit locally). Tests replace this function."""
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as smtp:
        smtp.send_message(msg)


def send_reply(session: Session, job: ClaimedJob) -> None:
    """Handler for "send_reply" jobs. Runs in a session bound to job.tenant_id."""
    draft = session.scalar(select(Draft).where(Draft.email_id == job.email_id))
    if draft is None:
        raise LookupError(f"no draft for email {job.email_id}")
    if draft.status == "sent":
        log.info("draft %s already sent; skipping", draft.id)
        return
    if draft.status != "approved":
        log.warning("draft %s is %s, not approved; not sending", draft.id, draft.status)
        return

    email = session.get(Email, job.email_id)
    tenant = session.get(Tenant, job.tenant_id)
    msg = build_reply(tenant, email, draft)
    session.commit()  # don't hold a transaction open while talking to the mail server

    deliver(msg)  # an SMTP error raises, and the job queue retries with backoff

    draft.status = "sent"
    draft.sent_at = func.now()
    email.status = "sent"
    email.error = None
    audit.record(session, job.tenant_id, "email.sent", actor="system", email_id=email.id,
                 to=msg["To"], subject=msg["Subject"], message_id=msg["Message-ID"])
