"""Database tables (SQLAlchemy ORM models).

Every business table carries tenant_id, and Postgres row-level security (see the
0001 migration) makes the database itself enforce that a request only sees its
own tenant's rows. Child tables reference emails by (email_id, tenant_id), so a
child row can never point at another tenant's email.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMAIL_STATUSES = (
    "received",  # stored, waiting for the AI pipeline
    "processing",  # worker is triaging / extracting / drafting
    "awaiting_approval",  # draft ready, a human must approve or reject
    "approved",  # a human approved the reply; it is queued to send
    "needs_review",  # AI output failed validation; a human handles it manually
    "sent",  # approved reply was sent
    "rejected",  # human rejected the draft
    "failed",  # unrecoverable error
)
EMAIL_CATEGORIES = ("load_tender", "rate_request", "status_update", "invoice", "other")
DRAFT_STATUSES = ("pending", "approved", "rejected", "sent")
JOB_STATUSES = ("queued", "running", "done", "failed")


def _one_of(column: str, values: tuple[str, ...], name: str) -> CheckConstraint:
    allowed = ", ".join(f"'{v}'" for v in values)
    return CheckConstraint(f"{column} IN ({allowed})", name=name)


def _email_fk() -> ForeignKeyConstraint:
    # Composite FK: the child's tenant_id must equal the parent email's tenant_id.
    return ForeignKeyConstraint(
        ["email_id", "tenant_id"], ["emails.id", "emails.tenant_id"], ondelete="CASCADE"
    )


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    """A brokerage using the product."""

    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Email(Base):
    """An inbound freight email and where it is in the pipeline."""

    __tablename__ = "emails"
    __table_args__ = (
        # Idempotent ingestion: the same Message-ID is stored once per tenant.
        UniqueConstraint("tenant_id", "message_id", name="uq_emails_tenant_message"),
        # Target for the composite foreign keys on child tables.
        UniqueConstraint("id", "tenant_id", name="uq_emails_id_tenant"),
        _one_of("status", EMAIL_STATUSES, "ck_emails_status"),
        _one_of("category", EMAIL_CATEGORIES, "ck_emails_category"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    message_id: Mapped[str] = mapped_column(String(998))
    from_address: Mapped[str] = mapped_column(String(320))
    to_address: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), server_default="received")
    category: Mapped[str | None] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class LoadDetails(Base):
    """Structured load data the AI extracted from an email (one row per email)."""

    __tablename__ = "load_details"
    __table_args__ = (_email_fk(),)

    email_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    origin: Mapped[str | None] = mapped_column(String(200))
    destination: Mapped[str | None] = mapped_column(String(200))
    pickup_date: Mapped[date | None] = mapped_column(Date)
    equipment: Mapped[str | None] = mapped_column(String(100))
    weight_lbs: Mapped[int | None] = mapped_column(Integer)
    rate_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    reference_number: Mapped[str | None] = mapped_column(String(100))
    # The model's raw validated output, kept for debugging and evaluation.
    raw: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Draft(Base):
    """The AI-drafted reply. Nothing is sent until a human approves it."""

    __tablename__ = "drafts"
    __table_args__ = (
        _email_fk(),
        UniqueConstraint("email_id", name="uq_drafts_email"),
        _one_of("status", DRAFT_STATUSES, "ck_drafts_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    email_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    body: Mapped[str] = mapped_column(Text)  # what will be (or was) sent, after any human edits
    ai_body: Mapped[str] = mapped_column(Text)  # what the AI originally wrote
    status: Mapped[str] = mapped_column(String(32), server_default="pending")
    decided_by: Mapped[str | None] = mapped_column(String(200))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set on approval; guarantees the reply is sent at most once.
    send_idempotency_key: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Job(Base):
    """A unit of background work, queued in Postgres (no Redis needed).

    Jobs hold only pointers (tenant_id, email_id), never email content, so the queue can be
    shared across tenants: the worker claims any tenant's job, then does the actual work in a
    session bound to that job's tenant, where row-level security applies as usual.
    """

    __tablename__ = "jobs"
    __table_args__ = (
        _email_fk(),
        _one_of("status", JOB_STATUSES, "ck_jobs_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    email_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    kind: Mapped[str] = mapped_column(String(64))  # e.g. "process_email"
    status: Mapped[str] = mapped_column(String(16), server_default="queued")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, server_default="3")
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AuditEvent(Base):
    """Append-only record of who did what. The app role can INSERT but never UPDATE or DELETE."""

    __tablename__ = "audit_events"
    __table_args__ = (
        ForeignKeyConstraint(["email_id", "tenant_id"], ["emails.id", "emails.tenant_id"]),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    email_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    actor: Mapped[str] = mapped_column(String(200))  # "system", "ai", or a user's name
    action: Mapped[str] = mapped_column(String(64))  # e.g. "email.received", "draft.approved"
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # clock_timestamp(), not now(): several events in one transaction still get distinct times.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
