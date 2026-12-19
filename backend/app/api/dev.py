"""Dev-only endpoints for demos. Disabled unless DEV_TOOLS=true (docker-compose sets it locally).

POST /dev/inbound-email lets the UI's "Simulate email" menu create an email without holding the
webhook secret. Real mail only arrives through the signed webhook.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.ingest import receive
from app.schemas import InboundEmail, IngestResponse

router = APIRouter(prefix="/dev", tags=["dev"])


class SimulatedEmail(BaseModel):
    tenant_slug: str = Field(min_length=1, max_length=64)
    from_address: str = Field(default="dispatch@shipper.example", max_length=320)
    subject: str = Field(max_length=998)
    text: str = Field(min_length=1, max_length=100_000)


def _dev_tools_enabled() -> None:
    if not settings.dev_tools:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")


@router.post("/inbound-email", response_model=IngestResponse, status_code=status.HTTP_202_ACCEPTED,
             dependencies=[Depends(_dev_tools_enabled)])
def simulate_inbound_email(req: SimulatedEmail, db: Session = Depends(get_db)) -> IngestResponse:
    """Pretend an email arrived for a tenant. Goes through the same ingestion as the webhook."""
    msg = InboundEmail(
        message_id=f"<{uuid.uuid4()}@simulated.freight-ai.local>",
        from_address=req.from_address,
        to=f"{req.tenant_slug}@{settings.inbound_domain}",
        subject=req.subject,
        text=req.text,
    )
    result = receive(db, msg)
    if result is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown tenant")
    return IngestResponse(email_id=result.email_id, status="accepted")
