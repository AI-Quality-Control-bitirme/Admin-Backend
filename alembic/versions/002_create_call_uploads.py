"""create call_uploads table

Revision ID: 002
Revises: 001
Create Date: 2026-12-08

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "002"
down_revision: Union[str, None] = "001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "call_uploads",
        sa.Column("call_id", sa.Uuid(), nullable=False),
        sa.Column("correlation_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("uploaded_by_id", sa.Uuid(), nullable=True),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["uploaded_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("call_id"),
    )
    op.create_index(
        op.f("ix_call_uploads_correlation_id"),
        "call_uploads",
        ["correlation_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_call_uploads_company_id"), "call_uploads", ["company_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_call_uploads_company_id"), table_name="call_uploads")
    op.drop_index(op.f("ix_call_uploads_correlation_id"), table_name="call_uploads")
    op.drop_table("call_uploads")
