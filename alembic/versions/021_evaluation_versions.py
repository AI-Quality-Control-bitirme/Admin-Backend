"""keep every evaluation of a call as a version

Revision ID: 021
Revises: 020
Create Date: 2026-12-24

The result a call already has becomes its version 1. Where somebody edited that result the
AI's own answer is gone, so ai_result stays empty there.
"""

import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "021"
down_revision: Union[str, None] = "020"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _add_column(table: str, name: str) -> None:
    if name not in {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}:
        op.add_column(table, sa.Column(name, sa.Integer(), nullable=True))


def upgrade() -> None:
    connection = op.get_bind()
    _add_column("call_uploads", "current_version")
    _add_column("published_cards", "version_number")
    if "evaluation_versions" not in sa.inspect(connection).get_table_names():
        op.create_table(
            "evaluation_versions",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column(
                "call_id",
                sa.Uuid(),
                sa.ForeignKey("call_uploads.call_id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("number", sa.Integer(), nullable=False),
            sa.Column("ai_result", sa.JSON(), nullable=True),
            sa.Column("draft", sa.JSON(), nullable=False),
            sa.Column("corrected_transcription_id", sa.Uuid(), nullable=True),
            sa.Column("speaker_corrections", sa.JSON(), nullable=True),
            sa.Column("transcript_text_edits", sa.JSON(), nullable=True),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
            ),
            sa.UniqueConstraint("call_id", "number", name="uq_evaluation_versions_call_number"),
        )
    _keep_existing_results(connection)


def _keep_existing_results(connection: sa.Connection) -> None:
    tables = sa.MetaData()
    # Declared here, not reflected: SQLite does not report the Uuid type.
    calls = sa.Table(
        "call_uploads",
        tables,
        sa.Column("call_id", sa.Uuid()),
        sa.Column("evaluation_draft", sa.JSON()),
        sa.Column("corrected_transcription_id", sa.Uuid()),
        sa.Column("speaker_corrections", sa.JSON()),
        sa.Column("transcript_text_edits", sa.JSON()),
        sa.Column("current_version", sa.Integer()),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    jobs = sa.Table(
        "evaluation_jobs",
        tables,
        sa.Column("call_id", sa.Uuid()),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )
    cards = sa.Table(
        "published_cards",
        tables,
        sa.Column("call_id", sa.Uuid()),
        sa.Column("version_number", sa.Integer()),
        sa.Column("card", sa.JSON()),
    )
    versions = sa.Table(
        "evaluation_versions",
        tables,
        sa.Column("id", sa.Uuid()),
        sa.Column("call_id", sa.Uuid()),
        sa.Column("number", sa.Integer()),
        sa.Column("ai_result", sa.JSON()),
        sa.Column("draft", sa.JSON()),
        sa.Column("corrected_transcription_id", sa.Uuid()),
        sa.Column("speaker_corrections", sa.JSON()),
        sa.Column("transcript_text_edits", sa.JSON()),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    evaluated_at = sa.func.coalesce(jobs.c.updated_at, calls.c.created_at)
    rows = connection.execute(
        sa.select(calls, evaluated_at.label("evaluated_at"))
        .select_from(calls.outerjoin(jobs, jobs.c.call_id == calls.c.call_id))
        .where(calls.c.current_version.is_(None))
    ).all()
    for row in rows:
        if not isinstance(row.evaluation_draft, dict):  # never evaluated, or a stored JSON null
            continue
        connection.execute(sa.insert(versions).values(
            id=uuid.uuid4(),
            call_id=row.call_id,
            number=1,
            ai_result=None if row.evaluation_draft.get("manually_edited") else row.evaluation_draft,
            draft=row.evaluation_draft,
            corrected_transcription_id=row.corrected_transcription_id,
            speaker_corrections=row.speaker_corrections,
            transcript_text_edits=row.transcript_text_edits,
            created_at=row.evaluated_at,
        ))
        connection.execute(
            sa.update(calls).where(calls.c.call_id == row.call_id).values(current_version=1)
        )
        # A card that differs may come from an evaluation a rerun has deleted since.
        card = connection.scalar(sa.select(cards.c.card).where(cards.c.call_id == row.call_id))
        if card == row.evaluation_draft:
            connection.execute(
                sa.update(cards).where(cards.c.call_id == row.call_id).values(version_number=1)
            )


def downgrade() -> None:
    op.drop_table("evaluation_versions")
    op.drop_column("published_cards", "version_number")
    op.drop_column("call_uploads", "current_version")
