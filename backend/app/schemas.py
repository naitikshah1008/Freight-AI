"""API response shapes (Pydantic). Like DTOs: the API never returns ORM objects directly."""

import uuid
from datetime import datetime

from typing import Literal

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
