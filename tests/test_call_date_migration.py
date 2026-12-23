"""Migration 020 adds the call date and keeps the calls that are there."""

import importlib.util
import uuid
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.db.base import Base
from app.models import CallUpload

PATH = Path(__file__).parents[1] / "alembic" / "versions" / "020_call_date.py"
NEW = {"call_date"}


def migrate(connection: sa.Connection, step: str) -> None:
    spec = importlib.util.spec_from_file_location("migration_020", PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, step)()


def columns(connection: sa.Connection) -> dict[str, bool]:
    return {c["name"]: c["nullable"] for c in sa.inspect(connection).get_columns("call_uploads")}


def test_adds_the_column_once_and_keeps_existing_calls() -> None:
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    table = CallUpload.__table__
    with engine.begin() as connection:
        connection.execute(sa.insert(table).values(
            call_id=uuid.uuid4(), correlation_id=uuid.uuid4(), company_id=uuid.uuid4(),
            original_filename="old.mp3", evaluation_draft={"overall_score": 75},
        ))
        migrate(connection, "downgrade")
        assert not NEW & columns(connection).keys()

        migrate(connection, "upgrade")
        migrate(connection, "upgrade")

        assert {name: columns(connection)[name] for name in NEW} == dict.fromkeys(NEW, True)
        row = connection.execute(sa.select(table)).one()
        assert (row.original_filename, row.evaluation_draft, row.call_date) == (
            "old.mp3", {"overall_score": 75}, None,
        )
