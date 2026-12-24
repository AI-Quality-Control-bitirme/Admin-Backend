"""Migration 021 turns the result every call already has into its first version."""

import importlib.util
import uuid
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.db.base import Base
from app.models import CallUpload
from app.models.call_upload import EvaluationVersion, PublishedCard

PATH = Path(__file__).parents[1] / "alembic" / "versions" / "021_evaluation_versions.py"


def migrate(connection: sa.Connection, step: str) -> None:
    spec = importlib.util.spec_from_file_location("migration_021", PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, step)()


def test_existing_results_become_version_one() -> None:
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    calls, versions, cards = CallUpload.__table__, EvaluationVersion.__table__, PublishedCard.__table__
    untouched, edited, empty = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    drafts = {
        untouched: {"overall_score": 75},
        edited: {"overall_score": 20, "manually_edited": True},
        empty: None,
    }
    with engine.begin() as connection:
        for call_id, draft in drafts.items():
            connection.execute(sa.insert(calls).values(
                call_id=call_id, correlation_id=uuid.uuid4(), company_id=uuid.uuid4(),
                original_filename="old.mp3", evaluation_draft=draft,
                transcript_text_edits={"seg-1": "Selam"} if call_id == edited else None,
            ))
        for call_id, card in ((edited, drafts[edited]), (untouched, {"overall_score": 40})):
            connection.execute(sa.insert(cards).values(call_id=call_id, approved_by=uuid.uuid4(), card=card))
        migrate(connection, "downgrade")
        assert "evaluation_versions" not in sa.inspect(connection).get_table_names()

        migrate(connection, "upgrade")
        migrate(connection, "upgrade")

        # Only the columns of this revision: later migrations add more.
        rows = {row.call_id: row for row in connection.execute(sa.select(
            versions.c.call_id, versions.c.number, versions.c.draft, versions.c.ai_result,
            versions.c.transcript_text_edits,
        ))}
        assert rows.keys() == {untouched, edited}
        assert (rows[untouched].number, rows[untouched].draft, rows[untouched].ai_result) == (
            1, {"overall_score": 75}, {"overall_score": 75},
        )
        assert (rows[edited].draft, rows[edited].ai_result) == (drafts[edited], None)
        assert rows[edited].transcript_text_edits == {"seg-1": "Selam"}
        current = dict(connection.execute(sa.select(calls.c.call_id, calls.c.current_version)).all())
        assert current == {untouched: 1, edited: 1, empty: None}
        # The other card was published before a rerun: its evaluation is gone, so it has no number.
        published = dict(connection.execute(sa.select(cards.c.call_id, cards.c.version_number)).all())
        assert published == {edited: 1, untouched: None}
