"""company hotel endpoint and agent tool selection

Revision ID: 005
Revises: 004
Create Date: 2026-12-08

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "005"
down_revision: Union[str, None] = "004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "company_hotel_endpoints",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("base_url", sa.String(length=500), nullable=False),
        sa.Column("api_token", sa.String(length=500), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("company_id"),
    )
    op.create_table(
        "company_agent_bindings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("agent_key", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", "agent_key", name="uq_company_agent"),
    )
    op.create_index("ix_company_agent_bindings_company_id", "company_agent_bindings", ["company_id"])
    op.create_table(
        "company_agent_tools",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("binding_id", sa.Uuid(), nullable=False),
        sa.Column("tool_key", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["binding_id"], ["company_agent_bindings.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("binding_id", "tool_key", name="uq_binding_tool"),
    )
    op.create_index("ix_company_agent_tools_binding_id", "company_agent_tools", ["binding_id"])


def downgrade() -> None:
    op.drop_index("ix_company_agent_tools_binding_id", table_name="company_agent_tools")
    op.drop_table("company_agent_tools")
    op.drop_index("ix_company_agent_bindings_company_id", table_name="company_agent_bindings")
    op.drop_table("company_agent_bindings")
    op.drop_table("company_hotel_endpoints")
