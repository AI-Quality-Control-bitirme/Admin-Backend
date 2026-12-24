"""Migration 022 adds the call type a person selected and keeps the calls that are there."""

import importlib.util
import uuid
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.db.base import Base
from app.models import CallUpload
from app.models.call_upload import EvaluationVersion

PATH = Path(__file__).parents[1] / "alembic" / "versions" / "022_selected_call_type.py"
TABLES = ("call_uploads", "evaluation_versions")


def migrate(connection: sa.Connection, step: str) -> None:
    spec = importlib.util.spec_from_file_location("migration_022", PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, step)()


def nullable(connection: sa.Connection) -> list[bool | None]:
    """Whether the column of each table may be empty. None: the table does not have it."""
    return [
        {c["name"]: c["nullable"] for c in sa.inspect(connection).get_columns(table)}.get("selected_call_type")
        for table in TABLES
    ]


def test_adds_the_columns_once_and_keeps_existing_calls() -> None:
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    calls, versions, call_id = CallUpload.__table__, EvaluationVersion.__table__, uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(sa.insert(calls).values(
            call_id=call_id, correlation_id=uuid.uuid4(), company_id=uuid.uuid4(),
            original_filename="old.mp3", evaluation_draft={"overall_score": 75},
        ))
        connection.execute(sa.insert(versions).values(call_id=call_id, number=1, draft={"overall_score": 75}))
        migrate(connection, "downgrade")
        assert nullable(connection) == [None, None]

        migrate(connection, "upgrade")
        migrate(connection, "upgrade")

        assert nullable(connection) == [True, True]
        call = connection.execute(sa.select(calls)).one()
        version = connection.execute(sa.select(versions)).one()
        assert (call.evaluation_draft, call.selected_call_type) == ({"overall_score": 75}, None)
        assert (version.draft, version.selected_call_type) == ({"overall_score": 75}, None)
