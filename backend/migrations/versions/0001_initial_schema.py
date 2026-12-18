"""Initial schema: tenants, emails, load details, drafts, audit log, row-level security.

Revision ID: 0001
Revises:
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "freight_app"
TENANT_TABLES = ("emails", "load_details", "drafts", "audit_events")

# The current tenant, set per transaction by app/tenancy.py. NULLIF turns "not set" ('') into NULL,
# so a missing tenant matches no rows instead of raising or matching everything.
CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def _uuid_pk() -> sa.Column:
    return sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _ts(name: str, default: str = "now()", nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text(default), nullable=nullable)


def _email_fk() -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["email_id", "tenant_id"], ["emails.id", "emails.tenant_id"], ondelete="CASCADE"
    )


def upgrade() -> None:
    op.create_table(
        "tenants",
        _uuid_pk(),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False, unique=True),
        _ts("created_at"),
    )

    op.create_table(
        "emails",
        _uuid_pk(),
        sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id"), nullable=False, index=True),
        sa.Column("message_id", sa.String(998), nullable=False),
        sa.Column("from_address", sa.String(320), nullable=False),
        sa.Column("to_address", sa.String(320), nullable=False),
        sa.Column("subject", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="received"),
        sa.Column("category", sa.String(32)),
        sa.Column("error", sa.Text),
        _ts("received_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("tenant_id", "message_id", name="uq_emails_tenant_message"),
        sa.UniqueConstraint("id", "tenant_id", name="uq_emails_id_tenant"),
        sa.CheckConstraint(
            "status IN ('received', 'processing', 'awaiting_approval', 'needs_review', "
            "'sent', 'rejected', 'failed')",
            name="ck_emails_status",
        ),
        sa.CheckConstraint(
            "category IN ('load_tender', 'rate_request', 'status_update', 'invoice', 'other')",
            name="ck_emails_category",
        ),
    )

    op.create_table(
        "load_details",
        sa.Column("email_id", UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("origin", sa.String(200)),
        sa.Column("destination", sa.String(200)),
        sa.Column("pickup_date", sa.Date),
        sa.Column("equipment", sa.String(100)),
        sa.Column("weight_lbs", sa.Integer),
        sa.Column("rate_usd", sa.Numeric(10, 2)),
        sa.Column("reference_number", sa.String(100)),
        sa.Column("raw", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        _ts("created_at"),
        _email_fk(),
    )

    op.create_table(
        "drafts",
        _uuid_pk(),
        sa.Column("email_id", UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("decided_by", sa.String(200)),
        _ts("decided_at", default="NULL", nullable=True),
        _ts("sent_at", default="NULL", nullable=True),
        sa.Column("send_idempotency_key", UUID(as_uuid=True), unique=True),
        _ts("created_at"),
        _ts("updated_at"),
        _email_fk(),
        sa.UniqueConstraint("email_id", name="uq_drafts_email"),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected', 'sent')", name="ck_drafts_status"),
    )

    op.create_table(
        "audit_events",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("email_id", UUID(as_uuid=True), index=True),
        sa.Column("actor", sa.String(200), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("details", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        _ts("created_at", default="clock_timestamp()"),
        sa.ForeignKeyConstraint(["email_id", "tenant_id"], ["emails.id", "emails.tenant_id"]),
    )

    # --- Row-level security -------------------------------------------------------------
    # ENABLE turns RLS on; FORCE applies it to the table owner too. Superusers still bypass it,
    # which is why the app connects as the separate, unprivileged freight_app role below.
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (tenant_id = {CURRENT_TENANT}) "  # which rows you can see/update/delete
            f"WITH CHECK (tenant_id = {CURRENT_TENANT})"  # which rows you can write
        )

    # --- Application role ---------------------------------------------------------------
    # Roles are cluster-wide, so create it only if it doesn't exist yet. The dev password is
    # fine locally; in production it would come from a secret manager.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                CREATE ROLE {APP_ROLE} LOGIN PASSWORD '{APP_ROLE}' NOSUPERUSER NOBYPASSRLS;
            END IF;
        END
        $$;
        """
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT SELECT ON tenants TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON emails, load_details, drafts TO {APP_ROLE}")
    # Audit log is append-only for the app: no UPDATE, no DELETE.
    op.execute(f"GRANT SELECT, INSERT ON audit_events TO {APP_ROLE}")
    op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}")


def downgrade() -> None:
    # The freight_app role is left in place: it is cluster-wide and may be used by other databases.
    for table in ("audit_events", "drafts", "load_details", "emails", "tenants"):
        op.drop_table(table)
