from fastapi import APIRouter
from sqlalchemy import select

from app.models import Email
from app.schemas import EmailOut
from app.tenancy import TenantDB

router = APIRouter(prefix="/emails", tags=["emails"])


@router.get("", response_model=list[EmailOut])
def list_emails(db: TenantDB) -> list[Email]:
    # No "WHERE tenant_id = ..." here on purpose: row-level security adds it in the database,
    # so a forgotten filter in application code cannot leak another tenant's data.
    return list(db.scalars(select(Email).order_by(Email.received_at.desc())))
