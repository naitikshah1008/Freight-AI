"""Inbound email webhook: the email provider calls this when mail arrives for a tenant."""

import hashlib
import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.ingest import ingest, tenant_for_recipient
from app.schemas import IngestResponse, InboundEmail
from app.tenancy import set_tenant

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

SIGNATURE_HEADER = "X-Freight-Signature"


def sign(body: bytes, secret: str | None = None) -> str:
    """HMAC-SHA256 of the raw request body, sent as 'sha256=<hex>' (same idea as Stripe/GitHub)."""
    secret = settings.webhook_secret if secret is None else secret
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def verified_email(
    request: Request,
    signature: Annotated[str | None, Header(alias=SIGNATURE_HEADER)] = None,
) -> InboundEmail:
    """Reject requests that weren't signed with our secret, then parse the body.

    The signature is checked against the exact raw bytes, before any JSON parsing, and with a
    constant-time comparison so an attacker can't guess it byte by byte from response timings.
    """
    raw = await request.body()
    if signature is None or not hmac.compare_digest(signature, sign(raw)):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid signature")
    try:
        return InboundEmail.model_validate_json(raw)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc


@router.post(
    "/inbound-email",
    response_model=IngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={200: {"description": "Duplicate delivery; the email was already stored"}},
)
def inbound_email(
    response: Response,
    msg: Annotated[InboundEmail, Depends(verified_email)],
    db: Session = Depends(get_db),
) -> IngestResponse:
    """Store the email and queue it for AI processing. Safe to call repeatedly with the same email.

    Returns 202 right away: the AI work happens later in the worker, so a slow model never makes
    the provider's request time out (which would make it retry and send duplicates).
    """
    tenant = tenant_for_recipient(db, msg.to)
    if tenant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No tenant for this recipient")
    tenant_id = tenant.id

    db.rollback()  # end the lookup transaction so the next one starts bound to the tenant
    set_tenant(db, tenant_id)
    result = ingest(db, tenant_id, msg)

    if not result.created:
        response.status_code = status.HTTP_200_OK
    return IngestResponse(email_id=result.email_id, status="accepted" if result.created else "duplicate")
