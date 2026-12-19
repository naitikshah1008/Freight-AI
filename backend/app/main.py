from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api import dev, emails, tenants, webhooks
from app.db import get_db

app = FastAPI(
    title="Freight AI",
    description="AI triage and reply drafting for freight email, with a human approving every send.",
    version="0.1.0",
)

app.include_router(tenants.router)
app.include_router(emails.router)
app.include_router(webhooks.router)
app.include_router(dev.router)


@app.get("/health")
def health(db: Session = Depends(get_db)) -> dict[str, str]:
    """Liveness check that also proves the database is reachable."""
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "ok"}
