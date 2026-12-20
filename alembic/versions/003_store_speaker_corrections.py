"""Store analyst speaker corrections without modifying STT data."""

import sqlalchemy as sa
from alembic import op

revision = "003"
down_revision = "002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("call_uploads", sa.Column("corrected_transcription_id", sa.Uuid()))
    op.add_column("call_uploads", sa.Column("speaker_corrections", sa.JSON()))


def downgrade() -> None:
    op.drop_column("call_uploads", "speaker_corrections")
    op.drop_column("call_uploads", "corrected_transcription_id")
