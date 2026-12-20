"""Panel call upload and status (SCRUM-81), backed by the STT Service."""

import logging
import uuid
from typing import Any

import httpx
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.call_upload import CallUpload
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.call import (
    STT_STATUS_TO_STAGE,
    TERMINAL_STAGES,
    CallStage,
    CallStatusRead,
    CallTranscriptRead,
    CallUploadMetadata,
    EvaluationPhase,
    SpeakerCorrectionsUpdate,
)
from app.services.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UpstreamRejectedError,
    UpstreamUnavailableError,
)
from app.services.stt_client import SttClient

logger = logging.getLogger(__name__)


class TranscriptNotReadyError(Exception):
    def __init__(self, stage: CallStage, error_message: str | None) -> None:
        message = (
            "Transcription failed"
            if stage is CallStage.FAILED
            else "Transcription is not ready yet"
        )
        super().__init__(message)
        self.message = message
        self.stage = stage
        self.error_message = error_message


def _detail(response: httpx.Response) -> Any:
    try:
        return response.json().get("detail", response.text)
    except ValueError:
        return response.text or f"HTTP {response.status_code}"


def _stage(stt_status: object) -> CallStage:
    stage = STT_STATUS_TO_STAGE.get(str(stt_status))
    if stage is None:
        raise UpstreamUnavailableError(f"STT Service returned unknown status {stt_status!r}")
    return stage


def _error_message(call: dict[str, Any], stage: CallStage) -> str | None:
    if stage is not CallStage.FAILED:
        return None
    transcriptions = sorted(
        call.get("transcriptions") or [], key=lambda item: item.get("created_at") or ""
    )
    for transcription in reversed(transcriptions):
        if transcription.get("error_message"):
            return str(transcription["error_message"])
    return "Transcription failed"


class CallService:
    def __init__(self, session: Session, stt: SttClient) -> None:
        self._session = session
        self._stt = stt

    def upload(
        self,
        *,
        actor: User,
        filename: str,
        content_type: str,
        content: bytes,
        metadata: CallUploadMetadata,
    ) -> CallStatusRead:
        company_id = self._require_company(actor)
        correlation_id = uuid.uuid4()
        response = self._stt.upload_call(
            filename=filename,
            content=content,
            content_type=content_type,
            metadata=metadata.model_dump(exclude_none=True),
            correlation_id=correlation_id,
        )
        if response.status_code != 201:
            logger.info(
                "STT rejected upload %s with HTTP %s",
                filename,
                response.status_code,
                extra={"correlation_id": str(correlation_id)},
            )
            raise UpstreamRejectedError(response.status_code, _detail(response))

        call = response.json()
        record = CallUpload(
            call_id=uuid.UUID(str(call["id"])),
            correlation_id=correlation_id,
            company_id=company_id,
            uploaded_by_id=actor.id,
            original_filename=filename[:255],
        )
        self._session.add(record)
        self._session.commit()
        self._session.refresh(record)
        logger.info(
            "Call %s uploaded by user %s",
            record.call_id,
            actor.id,
            extra={"correlation_id": str(correlation_id)},
        )
        return self._status(record, call)

    def get_status(self, *, actor: User, call_id: uuid.UUID) -> CallStatusRead:
        record = self._get_record(actor, call_id)
        return self._status_from_stt(record)

    def get_status_by_correlation(
        self, *, actor: User, correlation_id: uuid.UUID
    ) -> CallStatusRead:
        record = self._get_by_correlation(actor, correlation_id)
        return self._status_from_stt(record)

    def advance_evaluation(
        self,
        *,
        actor: User,
        call_id: uuid.UUID,
        fail: bool = False,
        error_message: str | None = None,
    ) -> CallStatusRead:
        """Move a transcribed call through the AIP stub: evaluating, then complete or failed.

        No evaluation HTTP call is made. The same correlation_id is what that request
        will carry once the AIP client exists.
        """
        record = self._get_record(actor, call_id)
        call = self._fetch_call(record)
        stt_stage = _stage(call.get("processing_status"))
        if stt_stage is CallStage.FAILED:
            raise ConflictError("Transcription failed; evaluation cannot start")
        if stt_stage is not CallStage.TRANSCRIBED:
            raise ConflictError("Transcription is not complete")

        phase = record.evaluation_phase
        if phase in (EvaluationPhase.COMPLETE.value, EvaluationPhase.FAILED.value):
            return self._status(record, call)
        if fail:
            if not error_message:
                raise ConflictError("A failed evaluation needs an error summary")
            record.evaluation_phase = EvaluationPhase.FAILED.value
            record.evaluation_error = error_message
            outcome = "failed"
        elif phase == EvaluationPhase.NONE.value:
            record.evaluation_phase = EvaluationPhase.EVALUATING.value
            outcome = "evaluating"
        else:
            record.evaluation_phase = EvaluationPhase.COMPLETE.value
            record.evaluation_error = None
            outcome = "evaluation_complete"
        self._session.commit()
        logger.info(
            "Evaluation stub for call %s is %s",
            record.call_id,
            outcome,
            extra={"correlation_id": str(record.correlation_id)},
        )
        return self._status(record, call)

    def _status_from_stt(self, record: CallUpload) -> CallStatusRead:
        call = self._fetch_call(record)
        logger.info(
            "Call %s status is %s",
            record.call_id,
            call.get("processing_status"),
            extra={"correlation_id": str(record.correlation_id)},
        )
        return self._status(record, call)

    def _fetch_call(self, record: CallUpload) -> dict[str, Any]:
        response = self._stt.get_call(record.call_id, correlation_id=record.correlation_id)
        if response.status_code == 404:
            raise NotFoundError("Call is no longer available in the STT Service")
        if response.status_code != 200:
            raise UpstreamUnavailableError(
                f"STT Service returned HTTP {response.status_code}"
            )
        body = response.json()
        if not isinstance(body, dict):
            raise UpstreamUnavailableError("STT Service returned an unexpected call body")
        return body

    def get_transcript(self, *, actor: User, call_id: uuid.UUID) -> CallTranscriptRead:
        record = self._get_record(actor, call_id)
        return self._apply_speaker_corrections(self._fetch_transcript(record), record)

    def save_speaker_corrections(
        self, *, actor: User, call_id: uuid.UUID, update: SpeakerCorrectionsUpdate,
    ) -> CallTranscriptRead:
        if actor.role != UserRole.HR:
            raise ForbiddenError("Only quality analysts can edit speaker roles")
        record = self._get_record(actor, call_id)
        raw = self._fetch_transcript(record)
        if raw.transcription_id != update.transcription_id:
            raise ConflictError("The transcript has changed; reload it before editing")
        original = {segment.segment_id: segment.speaker for segment in raw.segments}
        if not update.corrections.keys() <= original.keys():
            raise ValueError("Corrections refer to unknown transcript segments")

        # Lock only after the upstream read. Preserve edits to other segments
        # when analysts save changes to the same transcript concurrently.
        record = self._session.scalar(
            select(CallUpload)
            .where(CallUpload.call_id == call_id, CallUpload.company_id == actor.company_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if record is None:
            raise NotFoundError("Call not found")
        merged = dict(record.speaker_corrections or {}) if (
            record.corrected_transcription_id == raw.transcription_id
        ) else {}
        merged.update(update.corrections)
        record.corrected_transcription_id = raw.transcription_id
        record.speaker_corrections = {key: role for key, role in merged.items() if original.get(key) != role}
        result = self._apply_speaker_corrections(raw, record)
        self._session.commit()
        return result

    @staticmethod
    def _apply_speaker_corrections(raw: CallTranscriptRead, record: CallUpload) -> CallTranscriptRead:
        if record.corrected_transcription_id != raw.transcription_id or not record.speaker_corrections:
            return raw
        corrections = record.speaker_corrections
        return raw.model_copy(update={
            "segments": [
                segment.model_copy(update={"speaker": corrections[segment.segment_id]})
                if segment.segment_id in corrections else segment
                for segment in raw.segments
            ],
        })

    def _fetch_transcript(self, record: CallUpload) -> CallTranscriptRead:
        call_id = record.call_id
        response = self._stt.get_transcript(call_id, correlation_id=record.correlation_id)
        if response.status_code == 409:
            detail = _detail(response)
            detail = detail if isinstance(detail, dict) else {}
            raise TranscriptNotReadyError(
                _stage(detail.get("processing_status", "pending")),
                detail.get("error_message"),
            )
        if response.status_code == 404:
            raise NotFoundError(str(_detail(response)))
        if response.status_code != 200:
            raise UpstreamUnavailableError(
                f"STT Service returned HTTP {response.status_code}"
            )
        try:
            body = response.json()
            return CallTranscriptRead(
                call_id=record.call_id,
                correlation_id=record.correlation_id,
                transcription_id=body["transcription_id"],
                transcript_text=body["transcript_text"],
                language=body.get("language"),
                created_at=body["created_at"],
                segments=body.get("segments", []),
            )
        except (ValidationError, ValueError, KeyError, TypeError) as exc:
            raise UpstreamUnavailableError("STT Service returned an invalid transcript") from exc

    @staticmethod
    def _require_company(actor: User) -> uuid.UUID:
        if actor.company_id is None:
            raise ForbiddenError("Call uploads belong to a company account")
        return actor.company_id

    def _get_record(self, actor: User, call_id: uuid.UUID) -> CallUpload:
        company_id = self._require_company(actor)
        record = self._session.get(CallUpload, call_id)
        # Another company's call is reported as missing so its existence is not revealed.
        if record is None or record.company_id != company_id:
            raise NotFoundError("Call not found")
        return record

    def _get_by_correlation(self, actor: User, correlation_id: uuid.UUID) -> CallUpload:
        company_id = self._require_company(actor)
        record = self._session.scalar(
            select(CallUpload).where(CallUpload.correlation_id == correlation_id)
        )
        if record is None or record.company_id != company_id:
            raise NotFoundError("Call not found")
        return record

    @staticmethod
    def _status(record: CallUpload, call: dict[str, Any]) -> CallStatusRead:
        stt_stage = _stage(call.get("processing_status"))
        stage = _pipeline_stage(stt_stage, record.evaluation_phase)
        if stage is CallStage.FAILED and stt_stage is CallStage.FAILED:
            error_message = _error_message(call, stage)
        elif stage is CallStage.FAILED:
            error_message = record.evaluation_error or "Evaluation failed"
        else:
            error_message = None
        return CallStatusRead(
            call_id=record.call_id,
            correlation_id=record.correlation_id,
            original_filename=record.original_filename,
            stage=stage,
            is_terminal=stage in TERMINAL_STAGES,
            error_message=error_message,
            uploaded_at=record.created_at,
            updated_at=call.get("updated_at"),
        )


def _pipeline_stage(stt_stage: CallStage, phase: str) -> CallStage:
    if stt_stage is CallStage.FAILED:
        return CallStage.FAILED
    if phase == EvaluationPhase.FAILED.value:
        return CallStage.FAILED
    if phase == EvaluationPhase.EVALUATING.value:
        return CallStage.EVALUATING
    if phase == EvaluationPhase.COMPLETE.value:
        return CallStage.EVALUATION_COMPLETE
    return stt_stage
