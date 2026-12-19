"""API response shapes (Pydantic). Like DTOs: the API never returns ORM objects directly."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class TenantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str


class EmailOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    message_id: str
    from_address: str
    subject: str
    status: str
    category: str | None
    error: str | None
    received_at: datetime


class InboundEmail(BaseModel):
    """What the email provider posts to our webhook (a simplified, provider-neutral shape)."""

    model_config = ConfigDict(populate_by_name=True)

    message_id: str = Field(min_length=1, max_length=998)  # the email's Message-ID header
    from_address: str = Field(alias="from", min_length=3, max_length=320)
    to: str = Field(min_length=3, max_length=320)
    subject: str = Field(default="", max_length=998)
    text: str = Field(max_length=100_000)  # plain-text body; capped so one email can't flood the LLM


class IngestResponse(BaseModel):
    email_id: uuid.UUID
    status: Literal["accepted", "duplicate"]


class LoadDetailsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    origin: str | None
    destination: str | None
    pickup_date: date | None
    equipment: str | None
    weight_lbs: int | None
    rate_usd: Decimal | None
    reference_number: str | None
    raw: dict[str, Any]  # the model's output and any warnings, for the reviewer


class DraftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    body: str
    ai_body: str
    status: str
    decided_by: str | None
    decided_at: datetime | None
    sent_at: datetime | None


class AuditEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    actor: str
    action: str
    details: dict[str, Any]
    created_at: datetime


class EmailDetail(EmailOut):
    """Everything the review screen needs for one email."""

    to_address: str
    body: str
    load: LoadDetailsOut | None
    draft: DraftOut | None
    audit: list[AuditEventOut]


class ApproveRequest(BaseModel):
    # The text the dispatcher approved. Omit to send the draft as it is.
    body: str | None = Field(default=None, min_length=1, max_length=5000)


class RejectRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)
