"""Append-only audit log helper."""

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditEvent


def record(
    session: Session,
    tenant_id: uuid.UUID,
    action: str,
    actor: str,
    email_id: uuid.UUID | None = None,
    **details: Any,
) -> None:
    """Add an audit event to the session's current transaction.

    It commits together with the change it describes, so the log never claims something
    happened that was rolled back, and never misses something that was committed.
    """
    session.add(
        AuditEvent(tenant_id=tenant_id, email_id=email_id, actor=actor, action=action, details=details)
    )
