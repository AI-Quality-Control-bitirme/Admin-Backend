"""Durable evaluation queue and background worker (SCRUM-102)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.session import get_session_factory
from app.models.call_upload import CallUpload
from app.models.evaluation_job import EvaluationJob
from app.schemas.call import CallStage, EvaluationPhase
from app.services.aip_client import AipClient
from app.services.call_service import CallService
from app.services.errors import NotFoundError, UpstreamRejectedError, UpstreamUnavailableError
from app.services.evaluation_versions import add_evaluation, evaluation_failed
from app.services.stt_client import SttClient
from app.services.tool_log import replace_tool_logs

if TYPE_CHECKING:
    import httpx

logger = logging.getLogger(__name__)

# Uploaded, but the transcript is not ready. Calls from before this status have no job at all,
# so the worker never evaluates an old call on its own.
JOB_WAITING = "waiting"
JOB_PENDING = "pending"
JOB_PROCESSING = "processing"
JOB_COMPLETED = "completed"
JOB_FAILED = "failed"

# Seconds the worker waits after the first and after the second failed attempt.
RETRY_DELAYS_S = (15.0, 60.0)
# After this the worker stops asking for the transcript; opening the call still starts the evaluation.
TRANSCRIPT_WAIT_LIMIT = timedelta(days=1)
PROGRESS_TIMEOUT_S = 2.0

_aip_transport: httpx.BaseTransport | None = None
_stt_transport: httpx.BaseTransport | None = None
_worker_stop: threading.Event | None = None
_worker_thread: threading.Thread | None = None


def set_aip_transport_for_tests(transport: httpx.BaseTransport | None) -> None:
    """Tests inject a mock transport; production leaves this unset."""
    global _aip_transport
    _aip_transport = transport


def set_stt_transport_for_tests(transport: httpx.BaseTransport | None) -> None:
    global _stt_transport
    _stt_transport = transport


def _build_stt(settings: Settings) -> SttClient:
    admin_key = settings.stt_admin_api_key.get_secret_value().strip()
    return SttClient(
        settings.stt_service_url,
        timeout=settings.stt_timeout_seconds,
        admin_api_key=admin_key or None,
        transport=_stt_transport,
    )


def _build_aip(settings: Settings, timeout: float | None = None) -> AipClient:
    token = (
        settings.service_token.get_secret_value() if settings.service_token else None
    )
    return AipClient(
        settings.aip_service_url or "",
        timeout=timeout or settings.aip_timeout_seconds,
        service_token=token,
        transport=_aip_transport,
    )


@contextmanager
def _session_scope(session: Session | None) -> Iterator[Session]:
    """The given session, or a new one that is closed at the end."""
    if session is not None:
        yield session
        return
    with get_session_factory()() as own:
        yield own


def wait_for_transcript(session: Session, record: CallUpload) -> None:
    """Remember at upload that this call must be evaluated once its transcript is ready."""
    session.add(
        EvaluationJob(
            call_id=record.call_id, correlation_id=record.correlation_id, status=JOB_WAITING
        )
    )


def try_enqueue_evaluation(session: Session, record: CallUpload) -> bool:
    """Queue the call once its transcript is ready. True only for the one caller that queued it."""
    if session.get(EvaluationJob, record.call_id) is None:
        job = EvaluationJob(
            call_id=record.call_id,
            correlation_id=record.correlation_id,
            status=JOB_PENDING,
        )
        try:
            with session.begin_nested():
                session.add(job)
                session.flush()
        except IntegrityError:
            return False
    else:
        # The worker and a status request can get here together: the database lets one through.
        queued = session.execute(
            update(EvaluationJob)
            .where(EvaluationJob.call_id == record.call_id, EvaluationJob.status == JOB_WAITING)
            .values(status=JOB_PENDING)
        )
        if queued.rowcount != 1:
            return False
    mark_evaluating(record)
    return True


def enqueue_ready_transcripts(
    settings: Settings | None = None, *, session: Session | None = None
) -> int:
    """Queue every uploaded call whose transcript is ready, whether or not anyone opened it."""
    settings = settings or get_settings()
    if not settings.aip_enabled:
        return 0
    queued = 0
    with _session_scope(session) as db:
        records = db.scalars(
            select(CallUpload)
            .join(EvaluationJob, EvaluationJob.call_id == CallUpload.call_id)
            .where(EvaluationJob.status == JOB_WAITING)
            .where(EvaluationJob.created_at > datetime.now(timezone.utc) - TRANSCRIPT_WAIT_LIMIT)
            .order_by(EvaluationJob.created_at)
        ).all()
        if not records:
            return 0
        stt = _build_stt(settings)
        try:
            service = CallService(db, stt)
            for record in records:
                try:
                    stage = service.transcription_stage(record)
                except NotFoundError:
                    stage = CallStage.FAILED
                except UpstreamUnavailableError:
                    continue  # already logged; asked again at the next poll
                if stage is CallStage.TRANSCRIBED:
                    queued += try_enqueue_evaluation(db, record)
                elif stage is CallStage.FAILED:
                    db.delete(db.get(EvaluationJob, record.call_id))
                db.commit()
        finally:
            stt.close()
    return queued


def recover_interrupted_jobs(*, session: Session | None = None) -> int:
    """Take back jobs a restart cut off. Only for start-up: this service runs one worker."""
    with _session_scope(session) as db:
        jobs = db.scalars(select(EvaluationJob).where(EvaluationJob.status == JOB_PROCESSING)).all()
        for job in jobs:
            job.last_error = "The evaluation was interrupted by a restart"
            if job.attempt_count < job.max_attempts:
                job.status = JOB_PENDING
            else:
                job.status = JOB_FAILED
                record = db.get(CallUpload, job.call_id)
                if record is not None:
                    evaluation_failed(db, record, job.last_error)
            logger.warning(
                "Evaluation of call %s was interrupted, job is now %s",
                job.call_id,
                job.status,
                extra={"correlation_id": str(job.correlation_id)},
            )
        db.commit()
        return len(jobs)


def is_waiting_for_llm_limit(session: Session, record: CallUpload) -> bool:
    """Ask AIP only while it works on this call."""
    settings = get_settings()
    job = session.get(EvaluationJob, record.call_id)
    if not settings.aip_enabled or job is None or job.status != JOB_PROCESSING:
        return False
    aip = _build_aip(settings, timeout=PROGRESS_TIMEOUT_S)
    try:
        return aip.is_waiting_for_llm_limit(
            str(record.call_id), correlation_id=record.correlation_id
        )
    finally:
        aip.close()


def reset_job_for_rerun(session: Session, record: CallUpload) -> None:
    job = session.get(EvaluationJob, record.call_id)
    if job is None:
        session.add(
            EvaluationJob(
                call_id=record.call_id,
                correlation_id=record.correlation_id,
                status=JOB_PENDING,
            )
        )
        return
    if job.status == JOB_PROCESSING:
        raise ConflictEvaluatingError()
    job.status = JOB_PENDING
    job.attempt_count = 0
    job.last_error = None
    job.correlation_id = record.correlation_id


class ConflictEvaluatingError(Exception):
    pass


def mark_evaluating(record: CallUpload) -> bool:
    if record.evaluation_phase != EvaluationPhase.NONE.value:
        return False
    record.evaluation_phase = EvaluationPhase.EVALUATING.value
    record.evaluation_error = None
    return True


def _evaluation_payload(record: CallUpload, transcript) -> dict:
    return {
        "company_id": str(record.company_id),
        "correlation_id": str(record.correlation_id),
        "product_id": record.product_id,
        "call_date": record.call_date.isoformat() if record.call_date else None,
        "call_type": record.selected_call_type,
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


def _store_precheck_corrections(record: CallUpload, transcript, corrections) -> None:
    """Keep automatic STT spelling fixes unless a person already edited that segment."""
    if not isinstance(corrections, list) or not corrections:
        return
    current = {segment.segment_id: segment.text for segment in transcript.segments}
    same_transcript = record.corrected_transcription_id == transcript.transcription_id
    texts = dict(record.transcript_text_edits or {}) if same_transcript else {}
    changed = False
    for item in corrections:
        if not isinstance(item, dict):
            continue
        segment_id = item.get("segment_id")
        text = item.get("text")
        if not isinstance(segment_id, str) or segment_id not in current:
            continue
        if not isinstance(text, str) or not text.strip():
            continue
        if segment_id in texts:
            continue
        cleaned = text.strip()
        if cleaned == current[segment_id]:
            continue
        texts[segment_id] = cleaned
        changed = True
    if changed:
        record.corrected_transcription_id = transcript.transcription_id
        record.transcript_text_edits = texts


def _attach_transcript_to_draft(draft: dict, transcript) -> dict:
    draft = dict(draft)
    draft["transcript"] = {
        "transcription_id": str(transcript.transcription_id),
        "transcript_text": transcript.transcript_text,
        "language": transcript.language,
        "created_at": transcript.created_at.isoformat(),
        "segments": [segment.model_dump() for segment in transcript.segments],
    }
    return draft


def process_evaluation_job(session: Session, job: EvaluationJob, settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    record = session.get(CallUpload, job.call_id)
    if record is None:
        job.status = JOB_FAILED
        job.last_error = "Call record missing"
        session.commit()
        return

    job.attempt_count += 1
    job.status = JOB_PROCESSING
    job.last_error = None
    session.commit()

    stt = _build_stt(settings)
    aip = _build_aip(settings)
    try:
        service = CallService(session, stt)
        transcript = service.corrected_transcript(record)
        payload = _evaluation_payload(record, transcript)
        draft = aip.evaluate(
            str(record.call_id),
            payload,
            correlation_id=record.correlation_id,
        )
        tool_calls = draft.get("tool_calls") if isinstance(draft.get("tool_calls"), list) else []
        draft["tool_calls"] = replace_tool_logs(session, record, tool_calls)
        _store_precheck_corrections(record, transcript, draft.get("transcript_corrections"))
        transcript = service.corrected_transcript(record)
        record.evaluation_draft = _attach_transcript_to_draft(draft, transcript)
        record.evaluation_phase = EvaluationPhase.COMPLETE.value
        record.evaluation_error = None
        add_evaluation(session, record)
        job.status = JOB_COMPLETED
        job.last_error = None
        session.commit()
        logger.info(
            "Evaluation stored for call %s",
            record.call_id,
            extra={"correlation_id": str(record.correlation_id)},
        )
    except UpstreamRejectedError as exc:
        session.rollback()
        record = session.get(CallUpload, job.call_id)
        job = session.get(EvaluationJob, job.call_id)
        if record is None or job is None:
            return
        job.last_error = str(exc)[:500]
        job.status = JOB_FAILED
        evaluation_failed(session, record, job.last_error)
        session.commit()
    except UpstreamUnavailableError as exc:
        session.rollback()
        record = session.get(CallUpload, job.call_id)
        job = session.get(EvaluationJob, job.call_id)
        if record is None or job is None:
            return
        job.last_error = str(exc)[:500]
        if job.attempt_count >= job.max_attempts:
            job.status = JOB_FAILED
            evaluation_failed(session, record, job.last_error)
            logger.error(
                "Evaluation failed for call %s after %s attempts",
                record.call_id,
                job.attempt_count,
                extra={"correlation_id": str(record.correlation_id)},
            )
        else:
            job.status = JOB_PENDING
            logger.warning(
                "Evaluation attempt %s/%s failed for call %s, will retry",
                job.attempt_count,
                job.max_attempts,
                record.call_id,
                extra={"correlation_id": str(record.correlation_id)},
            )
        session.commit()
    except Exception as exc:
        session.rollback()
        record = session.get(CallUpload, job.call_id)
        job = session.get(EvaluationJob, job.call_id)
        if record is None or job is None:
            return
        job.last_error = str(exc)[:500]
        job.status = JOB_FAILED
        evaluation_failed(session, record, job.last_error)
        session.commit()
        logger.exception(
            "Evaluation failed for call %s",
            job.call_id,
            extra={"correlation_id": str(record.correlation_id) if record else "-"},
        )
    finally:
        aip.close()
        stt.close()


def _is_due(retry_delays_s: Sequence[float]):
    """A new job is due at once, a failed one after the delay of that attempt."""
    now = datetime.now(timezone.utc)
    last = len(retry_delays_s)
    due = [EvaluationJob.attempt_count == 0]
    for attempt, delay in enumerate(retry_delays_s, start=1):
        same = EvaluationJob.attempt_count >= attempt if attempt == last else EvaluationJob.attempt_count == attempt
        due.append(and_(same, EvaluationJob.updated_at <= now - timedelta(seconds=delay)))
    return or_(*due)


def claim_next_pending_job(
    session: Session, retry_delays_s: Sequence[float] = ()
) -> EvaluationJob | None:
    job = session.scalar(
        select(EvaluationJob)
        .where(EvaluationJob.status == JOB_PENDING)
        .where(EvaluationJob.attempt_count < EvaluationJob.max_attempts)
        .where(_is_due(retry_delays_s) if retry_delays_s else True)
        .order_by(EvaluationJob.created_at)
        .limit(1)
        .with_for_update()
    )
    if job is None:
        return None
    return job


def run_pending_jobs_once(
    settings: Settings | None = None,
    *,
    session: Session | None = None,
    retry_delays_s: Sequence[float] = (),
) -> int:
    """Process all currently claimable jobs. Returns how many were started."""
    settings = settings or get_settings()
    if not settings.aip_enabled:
        return 0
    processed = 0
    owns_session = session is None
    if owns_session:
        session = get_session_factory()()
    assert session is not None
    try:
        while True:
            job = claim_next_pending_job(session, retry_delays_s)
            if job is None:
                break
            process_evaluation_job(session, job, settings)
            processed += 1
    finally:
        if owns_session:
            session.close()
    return processed


def _worker_loop(stop: threading.Event, poll_seconds: float) -> None:
    recovered = False
    while not stop.is_set():
        try:
            if not recovered:
                recover_interrupted_jobs()
                recovered = True
        except Exception:
            logger.exception("Interrupted evaluations could not be recovered")
        try:
            enqueue_ready_transcripts()
        except Exception:
            logger.exception("Transcripts could not be checked")
        try:
            run_pending_jobs_once(retry_delays_s=RETRY_DELAYS_S)
        except Exception:
            logger.exception("Evaluation worker iteration failed")
        stop.wait(poll_seconds)


def start_evaluation_worker(*, poll_seconds: float = 2.0) -> None:
    global _worker_stop, _worker_thread
    settings = get_settings()
    if not settings.aip_enabled:
        return
    if _worker_thread is not None and _worker_thread.is_alive():
        return
    _worker_stop = threading.Event()
    _worker_thread = threading.Thread(
        target=_worker_loop,
        args=(_worker_stop, poll_seconds),
        name="evaluation-worker",
        daemon=True,
    )
    _worker_thread.start()
    logger.info("Evaluation worker started (poll=%ss)", poll_seconds)


def stop_evaluation_worker(timeout: float = 5.0) -> None:
    global _worker_stop, _worker_thread
    if _worker_stop is None:
        return
    _worker_stop.set()
    if _worker_thread is not None:
        _worker_thread.join(timeout=timeout)
    _worker_stop = None
    _worker_thread = None