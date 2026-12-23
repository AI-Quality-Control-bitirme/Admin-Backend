"""Run AIP evaluation for a transcribed call and store the draft scorecard."""

import logging
import uuid

from app.core.config import get_settings
from app.db.session import get_session_factory
from app.models.call_upload import CallUpload
from app.schemas.call import EvaluationPhase
from app.services.aip_client import AipClient
from app.services.call_service import CallService
from app.services.stt_client import SttClient

logger = logging.getLogger(__name__)


def run_evaluation_job(call_id: uuid.UUID) -> None:
    settings = get_settings()
    if not settings.aip_enabled:
        return
    session = get_session_factory()()
    stt = SttClient(settings.stt_service_url, timeout=settings.stt_timeout_seconds)
    aip = AipClient(
        settings.aip_service_url or "",
        timeout=settings.aip_timeout_seconds,
        service_token=settings.service_token.get_secret_value() if settings.service_token else None,
    )
    try:
        record = session.get(CallUpload, call_id)
        if record is None:
            return
        service = CallService(session, stt)
        transcript = service.corrected_transcript(record)
        payload = {
            "company_id": str(record.company_id),
            "correlation_id": str(record.correlation_id),
            "transcript": {
                "call_id": str(record.call_id),
                "segments": [
                    {
                        "segment_id": segment.segment_id,
                        "speaker": segment.speaker,
                        "start": segment.start_ms / 1000,
                        "end": segment.end_ms / 1000,
                        "text": segment.text,
                    }
                    for segment in transcript.segments
                ],
            },
        }
        draft = aip.evaluate(str(record.call_id), payload, correlation_id=record.correlation_id)
        draft["transcript"] = {
            "transcription_id": str(transcript.transcription_id),
            "transcript_text": transcript.transcript_text,
            "language": transcript.language,
            "created_at": transcript.created_at.isoformat(),
            "segments": [segment.model_dump() for segment in transcript.segments],
        }
        record.evaluation_draft = draft
        record.evaluation_phase = EvaluationPhase.COMPLETE.value
        record.evaluation_error = None
        session.commit()
        logger.info(
            "Evaluation stored for call %s",
            call_id,
            extra={"correlation_id": str(record.correlation_id)},
        )
    except Exception as exc:
        session.rollback()
        record = session.get(CallUpload, call_id)
        if record is not None:
            record.evaluation_error = str(exc)[:500]
            record.evaluation_phase = (
                EvaluationPhase.COMPLETE.value
                if record.evaluation_draft
                else EvaluationPhase.FAILED.value
            )
            session.commit()
        logger.exception("Evaluation failed for call %s", call_id)
    finally:
        aip.close()
        stt.close()
        session.close()


def mark_evaluating(record: CallUpload) -> bool:
    if record.evaluation_phase != EvaluationPhase.NONE.value:
        return False
    record.evaluation_phase = EvaluationPhase.EVALUATING.value
    record.evaluation_error = None
    return True
