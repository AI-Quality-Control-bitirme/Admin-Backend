"""agent rules and per-tool endpoints

Revision ID: 006
Revises: 005
Create Date: 2026-12-13

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "006"
down_revision: Union[str, None] = "005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("company_agent_tools", sa.Column("endpoint", sa.String(length=500), nullable=True))
    op.execute(
        "UPDATE company_agent_tools SET endpoint = 'https://replace.example' WHERE endpoint IS NULL"
    )
    op.alter_column("company_agent_tools", "endpoint", nullable=False)
    op.create_table(
        "company_agent_rules",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("binding_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("text", sa.String(length=500), nullable=False),
        sa.ForeignKeyConstraint(["binding_id"], ["company_agent_bindings.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_company_agent_rules_binding_id", "company_agent_rules", ["binding_id"])


def downgrade() -> None:
    op.drop_index("ix_company_agent_rules_binding_id", table_name="company_agent_rules")
    op.drop_table("company_agent_rules")
    op.drop_column("company_agent_tools", "endpoint")
