"""Migration 016 adds the evaluation queue to a database that skipped 011, and only there."""

import importlib.util
import uuid
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.db.base import Base
from app.models import EvaluationJob

PATH = Path(__file__).parents[1] / "alembic" / "versions" / "016_repair_evaluation_jobs.py"
TABLE = EvaluationJob.__table__


def migrate(connection: sa.Connection, step: str) -> None:
    spec = importlib.util.spec_from_file_location("migration_016", PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, step)()


def test_a_missing_queue_table_is_created_like_the_model() -> None:
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[t for t in Base.metadata.sorted_tables if t is not TABLE])
    with engine.begin() as connection:
        assert not sa.inspect(connection).has_table(TABLE.name)
        migrate(connection, "upgrade")
        found = sa.inspect(connection)
        columns = {column["name"]: column["nullable"] for column in found.get_columns(TABLE.name)}
        indexes = {index["name"] for index in found.get_indexes(TABLE.name)}
        keys = found.get_foreign_keys(TABLE.name)

    assert columns == {column.name: column.nullable for column in TABLE.columns}
    assert {index.name for index in TABLE.indexes} <= indexes
    assert [(key["referred_table"], key["options"]) for key in keys] == [("call_uploads", {"ondelete": "CASCADE"})]


def test_an_existing_queue_keeps_its_jobs_in_both_directions() -> None:
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    call_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(sa.insert(TABLE).values(call_id=call_id, correlation_id=uuid.uuid4(), status="failed", attempt_count=3))
        before = connection.execute(sa.select(TABLE)).all()
        for step in ("upgrade", "downgrade"):
            migrate(connection, step)
            assert connection.execute(sa.select(TABLE)).all() == before
