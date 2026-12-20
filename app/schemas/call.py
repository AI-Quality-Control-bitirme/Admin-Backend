import enum
import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class CallStage(str, enum.Enum):
    """Pipeline stage shown in the Panel; names follow the SCRUM-80 status contract."""

    UPLOADED = "uploaded"
    TRANSCRIBING = "transcribing"
    TRANSCRIBED = "transcribed"
    EVALUATING = "evaluating"
    EVALUATION_COMPLETE = "evaluation_complete"
    FAILED = "failed"


class EvaluationPhase(str, enum.Enum):
    """Persisted evaluation progress. STT status is stored by the STT Service."""

    NONE = "none"
    EVALUATING = "evaluating"
    COMPLETE = "complete"
    FAILED = "failed"


TERMINAL_STAGES = frozenset({CallStage.EVALUATION_COMPLETE, CallStage.FAILED})

STT_STATUS_TO_STAGE = {
    "pending": CallStage.UPLOADED,
    "processing": CallStage.TRANSCRIBING,
    "completed": CallStage.TRANSCRIBED,
    "failed": CallStage.FAILED,
}


class EvaluationAdvance(BaseModel):
    """Body for the evaluation stub. Omit it to move one stage forward."""

    fail: bool = False
    error_message: str | None = Field(default=None, min_length=1)


class CallUploadMetadata(BaseModel):
    external_call_id: str | None = Field(default=None, max_length=255)
    caller_number: str | None = Field(default=None, max_length=64)
    callee_number: str | None = Field(default=None, max_length=64)


class CallStatusRead(BaseModel):
    call_id: uuid.UUID
    correlation_id: uuid.UUID
    original_filename: str
    stage: CallStage
    is_terminal: bool
    error_message: str | None
    uploaded_at: datetime
    updated_at: datetime | None


class CallTranscriptRead(BaseModel):
    call_id: uuid.UUID
    correlation_id: uuid.UUID
    transcription_id: uuid.UUID
    transcript_text: str
    language: str | None
    created_at: datetime
