"""Remember which queued work the token of a terminal made: it never runs on the local server."""

import sqlalchemy as sa

from alembic import op

revision = "047"
down_revision = "046"
branch_labels = None
depends_on = None

_TABLES = ("task_runs", "scheduled_tasks", "monitoring_rules", "automation_rules")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(
            table,
            sa.Column("from_terminal", sa.Boolean(), nullable=False, server_default=sa.false()),
        )


def downgrade() -> None:
    for table in _TABLES:
        op.drop_column(table, "from_terminal")
