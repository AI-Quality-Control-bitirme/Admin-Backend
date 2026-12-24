"""store the day of the call

Revision ID: 020
Revises: 019
Create Date: 2026-12-23

It stays null for older calls: their date is unknown.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "020"
down_revision: Union[str, None] = "019"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("call_uploads")}
    if "call_date" not in columns:
        op.add_column("call_uploads", sa.Column("call_date", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("call_uploads", "call_date")
