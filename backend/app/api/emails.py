"""Inbox, review screen, and the human decision on each AI draft."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, status
from sqlalchemy import func, select, update

from app import audit, queue
from app.models import AuditEvent, Draft, Email, LoadDetails
from app.schemas import ApproveRequest, EmailDetail, EmailOut, RejectRequest
from app.tenancy import TenantDB

router = APIRouter(prefix="/emails", tags=["emails"])

# Who is acting. Demo only: in production this comes from the signed-in user's token,
# never from a header the client can set to anything.
CurrentUser = Annotated[str, Header(alias="X-User", min_length=1, max_length=200)]


@router.get("", response_model=list[EmailOut])
def list_emails(db: TenantDB) -> list[Email]:
    # No "WHERE tenant_id = ..." here on purpose: row-level security adds it in the database,
    # so a forgotten filter in application code cannot leak another tenant's data.
    return list(db.scalars(select(Email).order_by(Email.received_at.desc())))


@router.get("/{email_id}", response_model=EmailDetail)
def get_email(email_id: uuid.UUID, db: TenantDB) -> EmailDetail:
    return _detail(db, email_id)


@router.post("/{email_id}/draft/approve", response_model=EmailDetail)
def approve_draft(email_id: uuid.UUID, req: ApproveRequest, db: TenantDB, user: CurrentUser) -> EmailDetail:
    """Approve the reply (optionally edited) and queue it to send. Works once per draft."""
    draft = _draft_or_404(db, email_id)
    body = req.body.strip() if req.body else draft.body

    # Conditional update: only a still-pending draft can be approved. If two requests race
    # (double click, two dispatchers), Postgres lets exactly one of them match the row.
    approved = db.execute(
        update(Draft)
        .where(Draft.id == draft.id, Draft.status == "pending")
        .values(status="approved", body=body, decided_by=user, decided_at=func.now(),
                send_idempotency_key=uuid.uuid4())
    )
    if approved.rowcount == 0:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, f"Draft was already {_draft_or_404(db, email_id).status}")

    db.execute(update(Email).where(Email.id == email_id).values(status="approved"))
    queue.enqueue(db, draft.tenant_id, email_id, "send_reply")  # same transaction as the approval
    audit.record(db, draft.tenant_id, "draft.approved", actor=user, email_id=email_id,
                 edited=body != draft.ai_body)
    db.commit()
    return _detail(db, email_id)


@router.post("/{email_id}/draft/reject", response_model=EmailDetail)
def reject_draft(email_id: uuid.UUID, req: RejectRequest, db: TenantDB, user: CurrentUser) -> EmailDetail:
    """Reject the reply. Nothing will be sent."""
    draft = _draft_or_404(db, email_id)
    rejected = db.execute(
        update(Draft)
        .where(Draft.id == draft.id, Draft.status == "pending")
        .values(status="rejected", decided_by=user, decided_at=func.now())
    )
    if rejected.rowcount == 0:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, f"Draft was already {_draft_or_404(db, email_id).status}")

    db.execute(update(Email).where(Email.id == email_id).values(status="rejected"))
    audit.record(db, draft.tenant_id, "draft.rejected", actor=user, email_id=email_id, reason=req.reason)
    db.commit()
    return _detail(db, email_id)


def _draft_or_404(db: TenantDB, email_id: uuid.UUID) -> Draft:
    # RLS applies: another tenant's email id looks exactly like one that doesn't exist.
    draft = db.scalar(select(Draft).where(Draft.email_id == email_id))
    if draft is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No draft for this email")
    return draft


def _detail(db: TenantDB, email_id: uuid.UUID) -> EmailDetail:
    db.expire_all()  # re-read rows changed by the UPDATE statements above
    email = db.get(Email, email_id)
    if email is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Email not found")
    events = db.scalars(select(AuditEvent).where(AuditEvent.email_id == email_id).order_by(AuditEvent.id))
    return EmailDetail.model_validate({
        **EmailOut.model_validate(email).model_dump(),
        "to_address": email.to_address,
        "body": email.body,
        "load": db.get(LoadDetails, email_id),
        "draft": db.scalar(select(Draft).where(Draft.email_id == email_id)),
        "audit": list(events),
    })
