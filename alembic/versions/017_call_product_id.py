"""store the OTA product id chosen at upload

Revision ID: 017
Revises: 016
Create Date: 2026-12-23

The evaluation tools look up this product. Older calls stay null and the precheck
still maps the product from the transcript.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "017"
down_revision: Union[str, None] = "016"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("call_uploads")}
    if "product_id" not in columns:
        op.add_column("call_uploads", sa.Column("product_id", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("call_uploads", "product_id")
