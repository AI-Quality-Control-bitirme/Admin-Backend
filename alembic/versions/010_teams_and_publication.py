"""Company teams, call representatives and approved scorecards."""

import sqlalchemy as sa
from alembic import op

revision = "010"
down_revision = "009"


def upgrade() -> None:
    op.create_table(
        "teams",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("company_id", sa.Uuid(), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.UniqueConstraint("company_id", "name", name="uq_team_company_name"),
    )
    # Never guess a representative from the uploader on historical calls.
    op.add_column("users", sa.Column("team_id", sa.Uuid(), sa.ForeignKey("teams.id", ondelete="SET NULL")))
    op.create_index("ix_users_team_id", "users", ["team_id"])
    op.add_column("call_uploads", sa.Column("representative_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")))
    op.create_index("ix_call_uploads_representative_id", "call_uploads", ["representative_id"])
    op.add_column("call_uploads", sa.Column("representative_name", sa.String(120)))
    op.create_table(
        "published_cards",
        sa.Column("call_id", sa.Uuid(), sa.ForeignKey("call_uploads.call_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("approved_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("card", sa.JSON(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("published_cards")
    op.drop_column("call_uploads", "representative_name")
    op.drop_column("call_uploads", "representative_id")
    op.drop_column("users", "team_id")
    op.drop_table("teams")
