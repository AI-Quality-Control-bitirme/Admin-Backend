"""store the call type a person selected

Revision ID: 022
Revises: 021
Create Date: 2026-12-24

The AI's own answer stays in the evaluation. The column is null until a person selects a type.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "022"
down_revision: Union[str, None] = "021"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("call_uploads", "evaluation_versions")


def upgrade() -> None:
    for table in TABLES:
        columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}
        if "selected_call_type" not in columns:
            op.add_column(table, sa.Column("selected_call_type", sa.String(32), nullable=True))


def downgrade() -> None:
    for table in TABLES:
        op.drop_column(table, "selected_call_type")
