"""Durable evaluation job queue (SCRUM-102)."""

import sqlalchemy as sa
from alembic import op

revision = "011"
down_revision = "010"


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
    )
    op.create_index("ix_evaluation_jobs_correlation_id", "evaluation_jobs", ["correlation_id"])
    op.create_index("ix_evaluation_jobs_status", "evaluation_jobs", ["status"])


def downgrade() -> None:
    op.drop_index("ix_evaluation_jobs_status", table_name="evaluation_jobs")
    op.drop_index("ix_evaluation_jobs_correlation_id", table_name="evaluation_jobs")
    op.drop_table("evaluation_jobs")