import enum
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

from app.schemas.evaluation import CallType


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


PRODUCT_ID_PATTERN = r"^[A-Z0-9]+(-[A-Z0-9]+)*$"


class CallUploadMetadata(BaseModel):
    product_id: str = Field(min_length=1, max_length=32, pattern=PRODUCT_ID_PATTERN)
    external_call_id: str | None = Field(default=None, max_length=255)
    caller_number: str | None = Field(default=None, max_length=64)
    callee_number: str | None = Field(default=None, max_length=64)
    call_date: date | None = None

    @field_validator("call_date")
    @classmethod
    def _not_in_the_future(cls, value: date | None) -> date | None:
        # One day of margin: the local date can be ahead of UTC.
        if value and value > datetime.now(timezone.utc).date() + timedelta(days=1):
            raise ValueError("The call date is in the future")
        return value


class CallStatusRead(BaseModel):
    call_id: uuid.UUID
    correlation_id: uuid.UUID
    representative_id: uuid.UUID | None = None
    representative_name: str | None = None
    product_id: str | None = None
    call_date: date | None = None
    original_filename: str
    stage: CallStage
    is_terminal: bool
    error_message: str | None
    # The AI provider refuses more requests for now, so the evaluation takes longer.
    waiting_for_llm_limit: bool = False
    uploaded_at: datetime
    updated_at: datetime | None


class EvaluationVersionRead(BaseModel):
    number: int
    score: float | None
    created_at: datetime
    edited: bool
    current: bool
    published: bool


class CallListItem(BaseModel):
    """Company-scoped call row for the past scorecard list."""

    call_id: uuid.UUID
    correlation_id: uuid.UUID
    representative_id: uuid.UUID | None = None
    representative_name: str | None = None
    product_id: str | None = None
    original_filename: str
    uploaded_at: datetime
    evaluation_phase: EvaluationPhase
    overall_score: float | None = None
    # What the representative and the reports show. Null until the card is published.
    published_score: float | None = None
    call_type: str | None = None
    # The AI is not sure of the result: the score counts only once the card is published.
    review_required: bool = False
    scorecard_ready: bool
    error_message: str | None = None


SpeakerRole = Literal["representative", "customer"]
SegmentID = Annotated[str, Field(min_length=1, max_length=128)]


class TranscriptSegment(BaseModel):
    segment_id: SegmentID
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    text: str
    speaker: SpeakerRole

    @model_validator(mode="after")
    def check_time_range(self) -> "TranscriptSegment":
        if self.end_ms < self.start_ms:
            raise ValueError("end_ms must not precede start_ms")
        return self

    @computed_field
    @property
    def start(self) -> float:
        return self.start_ms / 1000

    @computed_field
    @property
    def end(self) -> float:
        return self.end_ms / 1000


class SpeakerCorrectionsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transcription_id: uuid.UUID
    corrections: dict[SegmentID, SpeakerRole] = Field(min_length=1)


class TranscriptSegmentEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    segment_id: SegmentID
    speaker: SpeakerRole
    text: str = Field(min_length=1, max_length=4000)


class TranscriptEditsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transcription_id: uuid.UUID
    segments: list[TranscriptSegmentEdit] = Field(min_length=1)
    # The evaluation version the person was looking at.
    version_number: int | None = None


class CriterionScoreEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    criterion_id: str = Field(min_length=1, max_length=32)
    score: int | None = Field(default=None, ge=0, le=5)
    reason: str = Field(min_length=1, max_length=2000)


class AgentScoreEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent: str = Field(min_length=1, max_length=64)
    criteria: list[CriterionScoreEdit] = Field(min_length=1)


class EvaluationDraftUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agents: list[AgentScoreEdit] = Field(min_length=1)
    # The evaluation version the person was looking at.
    version_number: int | None = None


class EvaluationRerun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # For a call whose type the AI did not find. Without it an earlier selection stays.
    call_type: CallType | None = None


class CallTranscriptRead(BaseModel):
    call_id: uuid.UUID
    correlation_id: uuid.UUID
    transcription_id: uuid.UUID
    transcript_text: str
    language: str | None
    created_at: datetime
    segments: list[TranscriptSegment] = Field(default_factory=list)
