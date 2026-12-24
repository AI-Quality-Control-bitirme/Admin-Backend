import hashlib
import json
import uuid
from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CallUpload(Base):
    """A call recording uploaded through the Panel and stored by the STT Service."""

    __tablename__ = "call_uploads"

    # Same id as the call record in the STT Service.
    call_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    correlation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, nullable=False, unique=True, index=True
    )
    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    representative_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    representative_name: Mapped[str | None] = mapped_column(String(120))
    product_id: Mapped[str | None] = mapped_column(String(32))
    # The day the call took place. Unknown for calls uploaded before the field existed.
    call_date: Mapped[date | None] = mapped_column(Date)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    corrected_transcription_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    speaker_corrections: Mapped[dict[str, str] | None] = mapped_column(JSON)
    transcript_text_edits: Mapped[dict[str, str] | None] = mapped_column(JSON)
    # The type a person selected because the AI found none. The AI's own answer stays in the draft.
    selected_call_type: Mapped[str | None] = mapped_column(String(32))
    evaluation_phase: Mapped[str] = mapped_column(
        String(32), nullable=False, default="none", server_default="none"
    )
    evaluation_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    evaluation_draft: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Which EvaluationVersion evaluation_draft is the working copy of.
    current_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


def draft_version(draft: dict) -> str:
    """Stable revision for optimistic concurrency during approval."""
    return hashlib.sha256(json.dumps(draft, sort_keys=True).encode()).hexdigest()


class EvaluationVersion(Base):
    """One evaluation of a call, with the edits people made to it."""

    __tablename__ = "evaluation_versions"
    __table_args__ = (
        UniqueConstraint("call_id", "number", name="uq_evaluation_versions_call_number"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    call_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("call_uploads.call_id", ondelete="CASCADE"), nullable=False
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    # Exactly what the AI answered. People edit draft, never this. Null when it was already lost.
    ai_result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    draft: Mapped[dict] = mapped_column(JSON, nullable=False)
    corrected_transcription_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    speaker_corrections: Mapped[dict[str, str] | None] = mapped_column(JSON)
    transcript_text_edits: Mapped[dict[str, str] | None] = mapped_column(JSON)
    selected_call_type: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class EvaluationToolLog(Base):
    """One OTA tool call made while AIP evaluated the call."""

    __tablename__ = "evaluation_tool_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    call_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("call_uploads.call_id", ondelete="CASCADE"), nullable=False, index=True
    )
    correlation_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    evaluation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    audit_id: Mapped[str] = mapped_column(String(80), nullable=False)
    caller: Mapped[str] = mapped_column(String(64), nullable=False)
    tool: Mapped[str] = mapped_column(String(64), nullable=False)
    args: Mapped[dict] = mapped_column(JSON, nullable=False)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PublishedCard(Base):
    """A separately approved snapshot. Draft changes never become visible implicitly."""

    __tablename__ = "published_cards"

    call_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("call_uploads.call_id", ondelete="CASCADE"), primary_key=True)
    approved_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    card: Mapped[dict] = mapped_column(JSON)
    version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
