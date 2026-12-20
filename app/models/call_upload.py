import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String, Text, Uuid, func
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
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    corrected_transcription_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    speaker_corrections: Mapped[dict[str, str] | None] = mapped_column(JSON)
    transcript_text_edits: Mapped[dict[str, str] | None] = mapped_column(JSON)
    evaluation_phase: Mapped[str] = mapped_column(
        String(32), nullable=False, default="none", server_default="none"
    )
    evaluation_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    evaluation_draft: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
