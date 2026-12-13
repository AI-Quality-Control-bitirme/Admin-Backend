"""evaluation progress on call_uploads

Revision ID: 003_evaluation_phase
Revises: 002
Create Date: 2026-12-13

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "003_evaluation_phase"
down_revision: Union[str, None] = "002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "call_uploads",
        sa.Column(
            "evaluation_phase",
            sa.String(length=32),
            nullable=False,
            server_default="none",
        ),
    )
    op.add_column(
        "call_uploads",
        sa.Column("evaluation_error", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("call_uploads", "evaluation_error")
    op.drop_column("call_uploads", "evaluation_phase")
