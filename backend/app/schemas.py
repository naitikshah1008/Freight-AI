"""API response shapes (Pydantic). Like DTOs: the API never returns ORM objects directly."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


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
