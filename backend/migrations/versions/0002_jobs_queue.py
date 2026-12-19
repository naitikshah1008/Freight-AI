"""Background job queue in Postgres.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-18

No row-level security on this table, on purpose: the worker must claim jobs from every
tenant. Jobs hold only ids (tenant_id, email_id), never email content; the worker reads
the email in a session bound to the job's tenant, where RLS applies as usual.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "freight_app"


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=False),
        sa.Column("email_id", UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="queued"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer, nullable=False, server_default="3"),
        sa.Column("run_after", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("locked_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(
            ["email_id", "tenant_id"], ["emails.id", "emails.tenant_id"], ondelete="CASCADE"
        ),
        sa.CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="ck_jobs_status"),
    )
    # The worker's claim query only looks at unfinished jobs, so index just those rows.
    op.create_index(
        "ix_jobs_claimable",
        "jobs",
        ["run_after", "id"],
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )

    op.execute(f"GRANT SELECT, INSERT, UPDATE ON jobs TO {APP_ROLE}")
    op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}")


def downgrade() -> None:
    op.drop_table("jobs")
