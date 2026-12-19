"""Approval flow: an "approved" email status and the AI's original draft text.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_STATUSES = "'received', 'processing', 'awaiting_approval', 'needs_review', 'sent', 'rejected', 'failed'"
NEW_STATUSES = OLD_STATUSES + ", 'approved'"


def upgrade() -> None:
    # "approved" = a human approved the reply and it is queued to send.
    op.drop_constraint("ck_emails_status", "emails", type_="check")
    op.create_check_constraint("ck_emails_status", "emails", f"status IN ({NEW_STATUSES})")

    # What the AI wrote, kept even after a human edits `body`. Comparing the two shows how often
    # (and how much) people change the AI's drafts: the real-world quality metric.
    op.add_column("drafts", sa.Column("ai_body", sa.Text))
    op.execute("UPDATE drafts SET ai_body = body")
    op.alter_column("drafts", "ai_body", nullable=False)


def downgrade() -> None:
    op.drop_column("drafts", "ai_body")
    op.execute("UPDATE emails SET status = 'awaiting_approval' WHERE status = 'approved'")
    op.drop_constraint("ck_emails_status", "emails", type_="check")
    op.create_check_constraint("ck_emails_status", "emails", f"status IN ({OLD_STATUSES})")
