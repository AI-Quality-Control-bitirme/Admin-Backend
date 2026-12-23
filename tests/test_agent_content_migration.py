"""Migration 014 fills the three agents that had no criteria, without touching an edited one."""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.db.base import Base
from app.evaluation import catalog
from app.models import CatalogAgent

PATH = Path(__file__).parents[1] / "alembic" / "versions" / "014_specialist_agents.py"


def migrate(connection: sa.Connection, step: str) -> None:
    spec = importlib.util.spec_from_file_location("migration_014", PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, step)()


def rows(connection: sa.Connection) -> dict[str, sa.Row]:
    return {row.key: row for row in connection.execute(sa.select(CatalogAgent.__table__))}


def test_the_content_is_added_and_an_edited_agent_is_left_alone() -> None:
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    old = catalog.read_seed("agents_v1.json")
    with engine.begin() as connection:
        connection.execute(sa.insert(CatalogAgent), [{**row, "position": i} for i, row in enumerate(old)])
        connection.execute(sa.update(CatalogAgent).where(CatalogAgent.key == "sales").values(
            prompt="Süper adminin metni", updated_at=sa.func.now()
        ))
        before = rows(connection)
        migrate(connection, "upgrade")
        after = rows(connection)
        migrate(connection, "downgrade")
        reverted = rows(connection)

    wanted = {agent.key: agent for agent in catalog.READY_AGENTS}
    for key in ("procedure", "problem_resolution"):
        assert after[key].is_ready
        assert after[key].prompt == wanted[key].prompt
        assert after[key].criteria == wanted[key].criteria
        assert after[key].requires_company_data == wanted[key].requires_company_data
    assert after["sales"] == before["sales"]
    assert after["communication"] == before["communication"]
    assert reverted == before
