"""the address of the agency API belongs to the tools of the company

Revision ID: 013
Revises: 012
Create Date: 2026-12-23

`company_agent_tools.endpoint` holds the addresses. The separate one, which the super admin
entered, is not read any more. Downgrading brings the table back empty.

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "013"
down_revision: Union[str, None] = "012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_table("company_ota_endpoints")


def downgrade() -> None:
    op.create_table(
        "company_ota_endpoints",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("base_url", sa.String(length=500), nullable=False),
        sa.Column("api_token", sa.String(length=500), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("company_id"),
    )
