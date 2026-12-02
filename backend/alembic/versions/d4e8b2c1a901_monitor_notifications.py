"""Monitor state-change notifications and per-owner alert preferences.

Revision ID: d4e8b2c1a901
Revises: c59e013daef9
Create Date: 2026-12-01
"""
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d4e8b2c1a901"
down_revision: str | Sequence[str] | None = "c59e013daef9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "monitor_notifications",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("monitor_id", sa.Text(), nullable=False),
        sa.Column("owner", sa.Text(), nullable=False),
        sa.Column("ticker", sa.Text(), nullable=False),
        sa.Column("prev_state", sa.Text(), nullable=False),
        sa.Column("new_state", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False, server_default="state_changed"),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("spot", sa.Float(), nullable=False),
        sa.Column("channels", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'[]'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["monitor_id"], ["operation_monitors.id"], ondelete="CASCADE"),
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS monitor_notifs_owner "
        "ON monitor_notifications(owner, read_at, created_at DESC)"
    )

    op.create_table(
        "monitor_alert_prefs",
        sa.Column("owner", sa.Text(), primary_key=True),
        sa.Column("email_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("webhook_url", sa.Text(), nullable=False, server_default=""),
        sa.Column("notify_on_state_change", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("monitor_alert_prefs")
    op.drop_table("monitor_notifications")
