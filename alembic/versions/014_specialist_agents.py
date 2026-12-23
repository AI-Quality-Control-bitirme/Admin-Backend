"""prompts and criteria of the procedure, sales and problem resolution agents

Revision ID: 014
Revises: 013
Create Date: 2026-12-23

They had a short placeholder text and no criteria, so they never ran. An agent that the super
admin already edited keeps its own content. A company that has one of them active gets its
results from the next evaluation on.

"""

import json
from pathlib import Path
from typing import Any, Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "014"
down_revision: Union[str, None] = "013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SEED = Path(__file__).parents[2] / "app" / "evaluation" / "seed"
CONTENT = ("prompt", "criteria", "requires_company_data", "is_ready")

catalog = sa.table(
    "catalog_agents",
    sa.column("key", sa.String),
    sa.column("prompt", sa.Text),
    sa.column("criteria", sa.JSON),
    sa.column("requires_company_data", sa.Boolean),
    sa.column("is_ready", sa.Boolean),
    sa.column("updated_at", sa.DateTime(timezone=True)),
)


def _read(name: str) -> dict[str, dict[str, Any]]:
    return {row["key"]: row for row in json.loads((SEED / name).read_text(encoding="utf-8"))}


def _write(rows: list[dict[str, Any]]) -> None:
    for row in rows:
        op.execute(
            catalog.update()
            .where(catalog.c.key == row["key"], catalog.c.updated_at.is_(None))
            .values({name: row[name] for name in CONTENT})
        )


def upgrade() -> None:
    _write(list(_read("agents_v2.json").values()))


def downgrade() -> None:
    old = _read("agents_v1.json")
    _write([old[key] for key in _read("agents_v2.json")])
