"""Storing inbound email: find the tenant, save the email once, queue it for the AI pipeline."""

import uuid
from dataclasses import dataclass
from email.utils import parseaddr

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import audit, queue
from app.config import settings
from app.models import Email, Tenant
from app.schemas import InboundEmail
from app.tenancy import set_tenant


def tenant_for_recipient(session: Session, to: str) -> Tenant | None:
    """Mail to acme@inbound.freight-ai.local belongs to the tenant with slug "acme"."""
    address = parseaddr(to)[1].lower()  # handles "Acme Ops <acme@inbound...>"
    local, _, domain = address.partition("@")
    if not local or domain != settings.inbound_domain:
        return None
    return session.scalar(select(Tenant).where(Tenant.slug == local))


@dataclass(frozen=True)
class IngestResult:
    email_id: uuid.UUID
    created: bool  # False when this Message-ID was already stored (a duplicate delivery)


def ingest(session: Session, tenant_id: uuid.UUID, msg: InboundEmail) -> IngestResult:
    """Store the email and queue processing, all in one transaction.

    Email providers retry webhooks, so the same message can arrive more than once. The unique
    (tenant_id, message_id) constraint plus ON CONFLICT DO NOTHING makes ingestion idempotent,
    even when two deliveries race: the database lets exactly one insert win.

    The session must already be bound to tenant_id (see app.tenancy.set_tenant).
    """
    email_id = session.scalar(
        insert(Email)
        .values(
            tenant_id=tenant_id,
            message_id=msg.message_id,
            from_address=msg.from_address,
            to_address=msg.to,
            subject=msg.subject,
            body=msg.text,
        )
        .on_conflict_do_nothing(constraint="uq_emails_tenant_message")
        .returning(Email.id)
    )

    if email_id is None:
        # Duplicate: return the existing email. RLS limits this lookup to the current tenant.
        existing = session.scalar(select(Email.id).where(Email.message_id == msg.message_id))
        return IngestResult(email_id=existing, created=False)

    queue.enqueue(session, tenant_id, email_id, "process_email")
    audit.record(
        session, tenant_id, "email.received", actor="webhook", email_id=email_id,
        message_id=msg.message_id, sender=msg.from_address, subject=msg.subject,
    )
    session.commit()
    return IngestResult(email_id=email_id, created=True)


def receive(session: Session, msg: InboundEmail) -> IngestResult | None:
    """Route an inbound email to its tenant and ingest it. Returns None if no tenant matches.

    `session` must not be bound to a tenant yet: the tenant comes from the recipient address.
    """
    tenant = tenant_for_recipient(session, msg.to)
    if tenant is None:
        return None
    tenant_id = tenant.id
    session.rollback()  # end the lookup transaction so the next one starts bound to the tenant
    set_tenant(session, tenant_id)
    return ingest(session, tenant_id, msg)
