"""Add the encrypted column for worker user passwords.

The values move at startup (backend/services/workspace/worker_password.py), not here: without
ENCRYPTION_KEY they have to stay where they are, and the key may be set later.

Going down drops the encrypted values. The passwords on the servers themselves stay the same.
"""

import sqlalchemy as sa

from alembic import op

revision = "046"
down_revision = "045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workspace_servers", sa.Column("worker_user_password_enc", sa.Text(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("workspace_servers", "worker_user_password_enc")
