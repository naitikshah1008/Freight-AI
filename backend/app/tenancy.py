"""Tenant context for row-level security.

How isolation works:
  1. The request says which tenant it is for (X-Tenant-ID header here; in production
     this would come from the authenticated user's token, never from the client).
  2. We store that tenant on the SQLAlchemy session.
  3. Every time the session starts a database transaction, we run
     set_config('app.tenant_id', <id>, true). The `true` makes it transaction-local,
     so it disappears at COMMIT/ROLLBACK and can never leak to the next request that
     reuses the same pooled connection.
  4. Postgres RLS policies compare each row's tenant_id to that setting. With no
     tenant set, the comparison is NULL and the query sees zero rows (fails closed).
"""

import uuid
from typing import Annotated

from fastapi import Depends, Header, HTTPException
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Tenant

TENANT_KEY = "tenant_id"


@event.listens_for(Session, "after_begin")
def _apply_tenant(session: Session, transaction, connection) -> None:
    tenant_id = session.info.get(TENANT_KEY)
    if tenant_id is not None:
        connection.execute(
            text("SELECT set_config('app.tenant_id', :tenant_id, true)"),
            {"tenant_id": str(tenant_id)},
        )


def set_tenant(session: Session, tenant_id: uuid.UUID) -> None:
    """Bind a session to one tenant. Must be called before the session runs any query."""
    if session.in_transaction():
        raise RuntimeError("set_tenant must be called before the session starts a transaction")
    session.info[TENANT_KEY] = tenant_id


def get_tenant_db(
    x_tenant_id: Annotated[uuid.UUID, Header()],
    db: Session = Depends(get_db),
) -> Session:
    """FastAPI dependency: a DB session scoped to the tenant in the X-Tenant-ID header."""
    set_tenant(db, x_tenant_id)
    if db.get(Tenant, x_tenant_id) is None:
        raise HTTPException(status_code=404, detail="Unknown tenant")
    return db


TenantDB = Annotated[Session, Depends(get_tenant_db)]
