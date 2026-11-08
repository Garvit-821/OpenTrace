"""outbox kind check, session membership, member updated_at

Revision ID: 4ba753660e97
Revises: ceb7de5d5303
Create Date: 2026-11-27 03:19:13.800112
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4ba753660e97"
down_revision: str | None = "ceb7de5d5303"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OUTBOX_KINDS = "('run.execute', 'evaluation.execute', 'comparison.compute', 'regression_check.compute', 'project.delete')"


def upgrade() -> None:
    # Sessions are disposable: drop any without a membership so the new foreign key always applies.
    op.execute(
        "DELETE FROM sessions s WHERE NOT EXISTS (SELECT 1 FROM workspace_members m "
        "WHERE m.workspace_id = s.workspace_id AND m.user_id = s.user_id)"
    )
    op.create_foreign_key(
        "fk_sessions_membership",
        "sessions",
        "workspace_members",
        ["workspace_id", "user_id"],
        ["workspace_id", "user_id"],
        ondelete="CASCADE",
    )
    op.add_column(
        "workspace_members",
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    # Autogenerate does not track CHECK constraints; this one is written by hand.
    op.create_check_constraint(op.f("ck_outbox_events_kind"), "outbox_events", f"kind IN {OUTBOX_KINDS}")


def downgrade() -> None:
    op.drop_constraint(op.f("ck_outbox_events_kind"), "outbox_events", type_="check")
    op.drop_column("workspace_members", "updated_at")
    op.drop_constraint("fk_sessions_membership", "sessions", type_="foreignkey")
