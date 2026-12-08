"""Panel call upload and status (SCRUM-81), backed by the STT Service."""

import logging
import uuid
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.models.call_upload import CallUpload
from app.models.user import User
from app.schemas.call import (
    STT_STATUS_TO_STAGE,
    TERMINAL_STAGES,
    CallStage,
    CallStatusRead,
    CallTranscriptRead,
    CallUploadMetadata,
)
from app.services.errors import (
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
                "STT rejected upload %s with HTTP %s (correlation_id=%s)",
                filename,
                response.status_code,
                correlation_id,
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
            "Call %s uploaded by user %s (correlation_id=%s)",
            record.call_id,
            actor.id,
            correlation_id,
        )
        return self._status(record, call)

    def get_status(self, *, actor: User, call_id: uuid.UUID) -> CallStatusRead:
        record = self._get_record(actor, call_id)
        response = self._stt.get_call(call_id, correlation_id=record.correlation_id)
        if response.status_code == 404:
            raise NotFoundError("Call is no longer available in the STT Service")
        if response.status_code != 200:
            raise UpstreamUnavailableError(
                f"STT Service returned HTTP {response.status_code}"
            )
        return self._status(record, response.json())

    def get_transcript(self, *, actor: User, call_id: uuid.UUID) -> CallTranscriptRead:
        record = self._get_record(actor, call_id)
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
        body = response.json()
        return CallTranscriptRead(
            call_id=record.call_id,
            correlation_id=record.correlation_id,
            transcription_id=body["transcription_id"],
            transcript_text=body["transcript_text"],
            language=body.get("language"),
            created_at=body["created_at"],
        )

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

    @staticmethod
    def _status(record: CallUpload, call: dict[str, Any]) -> CallStatusRead:
        stage = _stage(call.get("processing_status"))
        return CallStatusRead(
            call_id=record.call_id,
            correlation_id=record.correlation_id,
            original_filename=record.original_filename,
            stage=stage,
            is_terminal=stage in TERMINAL_STAGES,
            error_message=_error_message(call, stage),
            uploaded_at=record.created_at,
            updated_at=call.get("updated_at"),
        )
