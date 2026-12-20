"""catalog agent prompts and per-company prompt copies

Revision ID: 007
Revises: 006
Create Date: 2026-12-13

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "007"
down_revision: Union[str, None] = "006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "catalog_agents",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    from app.evaluation.catalog import READY_AGENTS

    catalog = sa.table(
        "catalog_agents",
        sa.column("key", sa.String),
        sa.column("title", sa.String),
        sa.column("prompt", sa.Text),
        sa.column("position", sa.Integer),
    )
    op.bulk_insert(
        catalog,
        [
            {"key": item.key, "title": item.title, "prompt": item.prompt, "position": index}
            for index, item in enumerate(READY_AGENTS)
        ],
    )
    op.add_column("company_agent_bindings", sa.Column("prompt", sa.Text(), nullable=True))
    op.execute(
        sa.text(
            """
            UPDATE company_agent_bindings AS b
            SET prompt = c.prompt
            FROM catalog_agents AS c
            WHERE b.agent_key = c.key
            """
        )
    )
    op.execute(sa.text("UPDATE company_agent_bindings SET prompt = '' WHERE prompt IS NULL"))
    op.alter_column("company_agent_bindings", "prompt", nullable=False)


def downgrade() -> None:
    op.drop_column("company_agent_bindings", "prompt")
    op.drop_table("catalog_agents")
