"""apply schema that local databases skipped during the rebase

Revision ID: 019
Revises: 018
Create Date: 2026-12-23

Local databases already had product_id and evaluation_tool_logs under older
revision numbers. After those revisions moved forward, Alembic would skip the
new 016-018 files on a database stamped at the old 018. This revision adds any
missing product, tool-log, evaluation-queue or password-reset schema.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "019"
down_revision: Union[str, None] = "018"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    upload_columns = {column["name"] for column in inspector.get_columns("call_uploads")}
    if "product_id" not in upload_columns:
        op.add_column("call_uploads", sa.Column("product_id", sa.String(length=32), nullable=True))

    if "evaluation_tool_logs" not in tables:
        op.create_table(
            "evaluation_tool_logs",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("call_id", sa.Uuid(), sa.ForeignKey("call_uploads.call_id", ondelete="CASCADE"), nullable=False),
            sa.Column("correlation_id", sa.Uuid(), nullable=False),
            sa.Column("evaluation_id", sa.String(length=64), nullable=False),
            sa.Column("audit_id", sa.String(length=80), nullable=False),
            sa.Column("caller", sa.String(length=64), nullable=False),
            sa.Column("tool", sa.String(length=64), nullable=False),
            sa.Column("args", sa.JSON(), nullable=False),
            sa.Column("ok", sa.Boolean(), nullable=False),
            sa.Column("data", sa.JSON(), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("error_code", sa.String(length=32), nullable=True),
            sa.Column("duration_ms", sa.Float(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_evaluation_tool_logs_call_id", "evaluation_tool_logs", ["call_id"])
        op.create_index("ix_evaluation_tool_logs_correlation_id", "evaluation_tool_logs", ["correlation_id"])

    if "evaluation_jobs" not in tables:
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

    user_columns = {column["name"] for column in inspector.get_columns("users")}
    if "session_version" not in user_columns:
        op.add_column("users", sa.Column("session_version", sa.Integer(), nullable=False, server_default="0"))
    if "reset_digest" not in user_columns:
        op.add_column("users", sa.Column("reset_digest", sa.String(64)))
    if "reset_expires_at" not in user_columns:
        op.add_column("users", sa.Column("reset_expires_at", sa.DateTime(timezone=True)))
    unique_names = {constraint["name"] for constraint in inspector.get_unique_constraints("users")}
    if "uq_users_reset_digest" not in unique_names:
        op.create_unique_constraint("uq_users_reset_digest", "users", ["reset_digest"])


def downgrade() -> None:
    pass
