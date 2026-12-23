"""store the OTA tool calls of each evaluation

Revision ID: 018
Revises: 017
Create Date: 2026-12-23

AIP returns every tool call of the run. Admin keeps them so a later review can
see which product, hotel and procedure lookups were made.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "018"
down_revision: Union[str, None] = "017"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if "evaluation_tool_logs" in sa.inspect(bind).get_table_names():
        return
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


def downgrade() -> None:
    op.drop_index("ix_evaluation_tool_logs_correlation_id", table_name="evaluation_tool_logs")
    op.drop_index("ix_evaluation_tool_logs_call_id", table_name="evaluation_tool_logs")
    op.drop_table("evaluation_tool_logs")
