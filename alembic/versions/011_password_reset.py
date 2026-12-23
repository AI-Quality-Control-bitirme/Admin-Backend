"""Single active reset link per user and revocable sessions."""

import sqlalchemy as sa
from alembic import op

revision = "011"
down_revision = "010"


def upgrade() -> None:
    op.add_column("users", sa.Column("session_version", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("users", sa.Column("reset_digest", sa.String(64)))
    op.add_column("users", sa.Column("reset_expires_at", sa.DateTime(timezone=True)))
    op.create_unique_constraint("uq_users_reset_digest", "users", ["reset_digest"])


def downgrade() -> None:
    op.drop_constraint("uq_users_reset_digest", "users", type_="unique")
    op.drop_column("users", "reset_expires_at")
    op.drop_column("users", "reset_digest")
    op.drop_column("users", "session_version")
