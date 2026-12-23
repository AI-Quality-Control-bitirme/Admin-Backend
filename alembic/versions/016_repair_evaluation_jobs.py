"""Create the evaluation queue in databases that skipped 011 (SCRUM-102).

011 was added before 012-014, so a database that had already run 012 or later never ran it.
"""

import sqlalchemy as sa
from alembic import op

revision = "016"
down_revision = "015"


def upgrade() -> None:
    op.create_table(
        "evaluation_jobs",
        sa.Column("call_id", sa.Uuid(), sa.ForeignKey("call_uploads.call_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("correlation_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        if_not_exists=True,
    )
    op.create_index("ix_evaluation_jobs_correlation_id", "evaluation_jobs", ["correlation_id"], if_not_exists=True)
    op.create_index("ix_evaluation_jobs_status", "evaluation_jobs", ["status"], if_not_exists=True)


def downgrade() -> None:
    """Keep the table: it belongs to 011, whose downgrade drops it."""
