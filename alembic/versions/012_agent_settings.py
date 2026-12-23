"""shared agents as parents of the company settings, and the OTA endpoint name

Revision ID: 012
Revises: 010
Create Date: 2026-12-23

011 belongs to the evaluation queue (SCRUM-102). If that one is merged first, set
`down_revision` to "011" so that there is only one head.

"""

import json
from pathlib import Path
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "012"
down_revision: Union[str, None] = "010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SEED_FILE = Path(__file__).parents[2] / "app" / "evaluation" / "seed" / "agents_v1.json"
RENAMED = {"product": "product_knowledge", "resolution": "problem_resolution"}
CALL_TYPES = ["enquiry", "booking", "date_change", "cancellation", "complaint"]

catalog = sa.table(
    "catalog_agents",
    sa.column("key", sa.String),
    sa.column("title", sa.String),
    sa.column("prompt", sa.Text),
    sa.column("position", sa.Integer),
    sa.column("criterion_prefix", sa.String),
    sa.column("criteria", sa.JSON),
    sa.column("requires_company_data", sa.Boolean),
    sa.column("is_ready", sa.Boolean),
)
bindings = sa.table(
    "company_agent_bindings",
    sa.column("agent_key", sa.String),
    sa.column("prompt", sa.Text),
    sa.column("call_types", sa.JSON),
    sa.column("criteria_overrides", sa.JSON),
)

NEW_CATALOG_COLUMNS = (
    ("criterion_prefix", sa.String(length=4)),
    ("criteria", sa.JSON()),
    ("requires_company_data", sa.Boolean()),
    ("is_ready", sa.Boolean()),
)


def upgrade() -> None:
    op.rename_table("company_hotel_endpoints", "company_ota_endpoints")

    for name, type_ in NEW_CATALOG_COLUMNS:
        op.add_column("catalog_agents", sa.Column(name, type_, nullable=True))
    op.add_column("catalog_agents", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("catalog_agents", sa.Column("updated_by", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_catalog_agents_updated_by", "catalog_agents", "users", ["updated_by"], ["id"], ondelete="SET NULL"
    )

    # The catalog had no editor until now, so its rows are replaced with the starting content.
    # 007 already wrote this content on a new database; the result is the same.
    op.execute(catalog.delete())
    rows = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    op.bulk_insert(catalog, [{**row, "position": index} for index, row in enumerate(rows)])
    for name, type_ in NEW_CATALOG_COLUMNS:
        op.alter_column("catalog_agents", name, existing_type=type_, nullable=False)

    for old, new in RENAMED.items():
        op.execute(bindings.update().where(bindings.c.agent_key == old).values(agent_key=new))
    op.add_column("company_agent_bindings", sa.Column("call_types", sa.JSON(), nullable=True))
    op.add_column("company_agent_bindings", sa.Column("criteria_overrides", sa.JSON(), nullable=True))
    op.execute(bindings.update().values(call_types=CALL_TYPES, criteria_overrides={}))
    op.alter_column("company_agent_bindings", "call_types", existing_type=sa.JSON(), nullable=False)
    op.alter_column("company_agent_bindings", "criteria_overrides", existing_type=sa.JSON(), nullable=False)
    # The copied prompt was never used by an evaluation. A company now reads the shared one.
    op.drop_column("company_agent_bindings", "prompt")
    op.create_foreign_key(
        "fk_company_agent_bindings_agent", "company_agent_bindings", "catalog_agents", ["agent_key"], ["key"]
    )

    op.create_table(
        "evaluation_config_snapshots",
        sa.Column("config_version", sa.String(length=64), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("config_version"),
    )
    op.create_index(
        "ix_evaluation_config_snapshots_company_id", "evaluation_config_snapshots", ["company_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_evaluation_config_snapshots_company_id", table_name="evaluation_config_snapshots")
    op.drop_table("evaluation_config_snapshots")

    op.drop_constraint("fk_company_agent_bindings_agent", "company_agent_bindings", type_="foreignkey")
    op.add_column("company_agent_bindings", sa.Column("prompt", sa.Text(), nullable=True))
    shared_prompt = (
        sa.select(catalog.c.prompt).where(catalog.c.key == bindings.c.agent_key).scalar_subquery()
    )
    op.execute(bindings.update().values(prompt=sa.func.coalesce(shared_prompt, "")))
    op.alter_column("company_agent_bindings", "prompt", existing_type=sa.Text(), nullable=False)
    op.drop_column("company_agent_bindings", "criteria_overrides")
    op.drop_column("company_agent_bindings", "call_types")
    for old, new in RENAMED.items():
        op.execute(bindings.update().where(bindings.c.agent_key == new).values(agent_key=old))
        op.execute(catalog.update().where(catalog.c.key == new).values(key=old))

    op.drop_constraint("fk_catalog_agents_updated_by", "catalog_agents", type_="foreignkey")
    for name in ("updated_by", "updated_at", *(name for name, _ in reversed(NEW_CATALOG_COLUMNS))):
        op.drop_column("catalog_agents", name)

    op.rename_table("company_ota_endpoints", "company_hotel_endpoints")
