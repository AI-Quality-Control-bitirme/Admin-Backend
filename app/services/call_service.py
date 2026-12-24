"""Panel call upload and status (SCRUM-81), backed by the STT Service."""

import logging
import uuid
from typing import Any

import httpx
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.call_upload import CallUpload, EvaluationVersion, PublishedCard, draft_version
from app.services.tool_log import tool_logs_for
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.call import (
    STT_STATUS_TO_STAGE,
    TERMINAL_STAGES,
    CallListItem,
    CallStage,
    CallStatusRead,
    CallTranscriptRead,
    CallUploadMetadata,
    EvaluationDraftUpdate,
    EvaluationPhase,
    EvaluationVersionRead,
    SpeakerCorrectionsUpdate,
    TranscriptEditsUpdate,
)
from app.services.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UpstreamRejectedError,
    UpstreamUnavailableError,
)
from app.services.evaluation_versions import (
    all_versions,
    find_version,
    save_current,
    use_version,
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
        representative_id: uuid.UUID,
        metadata: CallUploadMetadata,
    ) -> CallStatusRead:
        from app.core.config import get_settings
        from app.services.evaluation_queue import wait_for_transcript

        company_id = self._require_company(actor)
        representative = self._session.scalar(select(User).where(
            User.id == representative_id, User.company_id == company_id,
            User.role == UserRole.OPERATOR, User.is_active.is_(True),
        ))
        if not representative:
            raise ForbiddenError("Select an active representative in your company")
        correlation_id = uuid.uuid4()
        response = self._stt.upload_call(
            filename=filename,
            content=content,
            content_type=content_type,
            metadata=metadata.model_dump(exclude_none=True, exclude={"call_date"}),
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
            representative_id=representative.id,
            representative_name=representative.full_name,
            product_id=metadata.product_id,
            call_date=metadata.call_date,
            original_filename=filename[:255],
        )
        self._session.add(record)
        self._session.flush()
        if get_settings().aip_enabled:
            wait_for_transcript(self._session, record)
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
        return self._current_status(self._get_record(actor, call_id))

    def _current_status(self, record: CallUpload) -> CallStatusRead:
        from app.services.evaluation_queue import is_waiting_for_llm_limit

        status = self._status_from_stt(record)
        self._maybe_start_evaluation(record, status.stage)
        self._session.refresh(record)
        status = self._status_from_stt(record)
        if status.stage is CallStage.EVALUATING:
            status.waiting_for_llm_limit = is_waiting_for_llm_limit(self._session, record)
        return status

    def get_evaluation_draft(self, *, actor: User, call_id: uuid.UUID) -> dict:
        record = self._get_record(actor, call_id)
        if record.evaluation_phase != EvaluationPhase.COMPLETE.value or not record.evaluation_draft:
            raise ConflictError(record.evaluation_error or "Evaluation is not ready")
        return self._review_data(record)

    def get_evaluation_tools(self, *, actor: User, call_id: uuid.UUID) -> dict:
        record = self._get_record(actor, call_id)
        if record.evaluation_phase != EvaluationPhase.COMPLETE.value or not record.evaluation_draft:
            raise ConflictError(record.evaluation_error or "Evaluation is not ready")
        stored = tool_logs_for(self._session, record.call_id)
        draft_calls = (record.evaluation_draft or {}).get("tool_calls") or []
        return {"call_id": str(record.call_id), "tool_calls": stored or draft_calls}

    def _review_data(self, record: CallUpload) -> dict:
        draft = record.evaluation_draft or {}
        stored = tool_logs_for(self._session, record.call_id)
        review = {
            **self._with_original_transcript(record, draft),
            "tool_calls": stored or draft.get("tool_calls") or [],
            "version": draft_version(draft),
            "version_number": record.current_version,
            **self._publication(record, draft),
        }
        review.pop("agent_traces", None)
        return review

    def _publication(self, record: CallUpload, draft: dict) -> dict:
        """What the representative sees now, and whether this draft differs from it."""
        card = self._session.get(PublishedCard, record.call_id)
        return {
            "published": card is not None,
            "published_version": card.version_number if card else None,
            "published_score": card.card.get("overall_score") if card else None,
            "unpublished_changes": card is not None and draft_version(card.card) != draft_version(draft),
        }

    def list_evaluation_versions(
        self, *, actor: User, call_id: uuid.UUID
    ) -> list[EvaluationVersionRead]:
        record = self._get_record(actor, call_id)
        published = self._session.get(PublishedCard, record.call_id)
        published_number = published.version_number if published else None
        return [
            EvaluationVersionRead(
                number=version.number,
                score=version.draft.get("overall_score"),
                created_at=version.created_at,
                edited=version.draft.get("manually_edited") is True,
                current=version.number == record.current_version,
                published=version.number == published_number,
            )
            for version in all_versions(self._session, record)
        ]

    @staticmethod
    def _require_current_version(record: CallUpload, number: int | None) -> None:
        """A screen opened before a rerun or a change of version must not write into the new one."""
        if number is not None and number != record.current_version:
            raise ConflictError("Another version is current now; reload the scorecard")

    def _get_version(self, record: CallUpload, number: int) -> EvaluationVersion:
        version = find_version(self._session, record, number)
        if version is None:
            raise NotFoundError("Evaluation version not found")
        return version

    def get_evaluation_version(self, *, actor: User, call_id: uuid.UUID, number: int) -> dict:
        record = self._get_record(actor, call_id)
        version = self._get_version(record, number)
        review = {
            **self._with_original_transcript(record, version.draft),
            "tool_calls": version.draft.get("tool_calls") or [],
            "version": draft_version(version.draft),
            "version_number": version.number,
            **self._publication(record, version.draft),
        }
        review.pop("agent_traces", None)
        return review

    def use_evaluation_version(self, *, actor: User, call_id: uuid.UUID, number: int) -> dict:
        self._get_record(actor, call_id)
        record = self._locked_record(actor, call_id)
        version = self._get_version(record, number)
        if record.evaluation_phase == EvaluationPhase.EVALUATING.value:
            raise ConflictError("Evaluation is already running")
        save_current(self._session, record)
        use_version(self._session, record, version)
        self._session.commit()
        return self._review_data(record)

    def _with_original_transcript(self, record: CallUpload, draft: dict) -> dict:
        transcript = draft.get("transcript")
        if not isinstance(transcript, dict) or not isinstance(transcript.get("segments"), list):
            return draft
        originals: dict[str, str] = {}
        try:
            raw = self._fetch_transcript(record)
            originals = {segment.segment_id: segment.text for segment in raw.segments}
        except (TranscriptNotReadyError, NotFoundError, UpstreamUnavailableError, UpstreamRejectedError):
            originals = {}
        corrections = {
            item.get("segment_id"): item.get("original")
            for item in (draft.get("transcript_corrections") or [])
            if isinstance(item, dict)
        }
        segments = []
        for segment in transcript["segments"]:
            if not isinstance(segment, dict):
                segments.append(segment)
                continue
            item = dict(segment)
            segment_id = item.get("segment_id")
            original = originals.get(segment_id) if isinstance(segment_id, str) else None
            if original is None and isinstance(segment_id, str) and isinstance(corrections.get(segment_id), str):
                original = corrections[segment_id]
            if original is None:
                original = item.get("text")
            item["original_text"] = original
            segments.append(item)
        return {**draft, "transcript": {**transcript, "segments": segments}}

    def list_calls(self, *, actor: User) -> list[CallListItem]:
        company_id = self._require_company(actor)
        rows = self._session.execute(
            select(CallUpload, PublishedCard.card["overall_score"].as_float())
            .outerjoin(PublishedCard, PublishedCard.call_id == CallUpload.call_id)
            .where(CallUpload.company_id == company_id)
            .order_by(CallUpload.created_at.desc(), CallUpload.call_id.desc())
        ).all()
        return [self._list_item(record, published_score) for record, published_score in rows]

    def _maybe_start_evaluation(self, record: CallUpload, stage: CallStage) -> None:
        from app.core.config import get_settings
        from app.services.evaluation_queue import try_enqueue_evaluation

        settings = get_settings()
        if not settings.aip_enabled or stage is not CallStage.TRANSCRIBED:
            return
        if record.evaluation_phase != EvaluationPhase.NONE.value:
            return
        if try_enqueue_evaluation(self._session, record):
            self._session.commit()

    def get_status_by_correlation(
        self, *, actor: User, correlation_id: uuid.UUID
    ) -> CallStatusRead:
        return self._current_status(self._get_by_correlation(actor, correlation_id))

    def transcription_stage(self, record: CallUpload) -> CallStage:
        return _stage(self._fetch_call(record).get("processing_status"))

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
        return self.corrected_transcript(record)

    def corrected_transcript(self, record: CallUpload) -> CallTranscriptRead:
        return self._apply_transcript_edits(self._fetch_transcript(record), record)

    def save_speaker_corrections(
        self, *, actor: User, call_id: uuid.UUID, update: SpeakerCorrectionsUpdate,
    ) -> CallTranscriptRead:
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
        result = self._apply_transcript_edits(raw, record)
        self._put_transcript_in_draft(record, result)
        self._session.commit()
        return result

    def _put_transcript_in_draft(self, record: CallUpload, transcript: CallTranscriptRead) -> None:
        """The scorecard shows the transcript in the draft, so an edit must reach that copy too."""
        # During an evaluation the draft is the result from before it: leave that as it was.
        if not record.evaluation_draft or record.evaluation_phase != EvaluationPhase.COMPLETE.value:
            return
        record.evaluation_draft = {
            **record.evaluation_draft,
            "transcript": {
                "transcription_id": str(transcript.transcription_id),
                "transcript_text": transcript.transcript_text,
                "language": transcript.language,
                "created_at": transcript.created_at.isoformat(),
                "segments": [segment.model_dump() for segment in transcript.segments],
            },
        }
        save_current(self._session, record)

    def save_transcript_edits(
        self, *, actor: User, call_id: uuid.UUID, update: TranscriptEditsUpdate,
    ) -> CallTranscriptRead:
        record = self._get_record(actor, call_id)
        self._require_current_version(record, update.version_number)
        raw = self._fetch_transcript(record)
        if raw.transcription_id != update.transcription_id:
            raise ConflictError("The transcript has changed; reload it before editing")
        original = {segment.segment_id: segment for segment in raw.segments}
        edited_ids = [segment.segment_id for segment in update.segments]
        if len(edited_ids) != len(set(edited_ids)) or not set(edited_ids) <= original.keys():
            raise ValueError("Edits refer to unknown transcript segments")

        record = self._locked_record(actor, call_id)
        speakers = dict(record.speaker_corrections or {}) if (
            record.corrected_transcription_id == raw.transcription_id
        ) else {}
        texts = dict(record.transcript_text_edits or {}) if (
            record.corrected_transcription_id == raw.transcription_id
        ) else {}
        for segment in update.segments:
            source = original[segment.segment_id]
            if segment.speaker == source.speaker:
                speakers.pop(segment.segment_id, None)
            else:
                speakers[segment.segment_id] = segment.speaker
            cleaned = segment.text.strip()
            if cleaned == source.text:
                texts.pop(segment.segment_id, None)
            else:
                texts[segment.segment_id] = cleaned
        record.corrected_transcription_id = raw.transcription_id
        record.speaker_corrections = speakers or None
        record.transcript_text_edits = texts or None
        result = self._apply_transcript_edits(raw, record)
        self._put_transcript_in_draft(record, result)
        self._session.commit()
        return result

    def save_evaluation_draft(
        self, *, actor: User, call_id: uuid.UUID, update: EvaluationDraftUpdate,
    ) -> dict:
        record = self._get_record(actor, call_id)
        if record.evaluation_phase != EvaluationPhase.COMPLETE.value or not record.evaluation_draft:
            raise ConflictError(record.evaluation_error or "Evaluation is not ready")
        self._require_current_version(record, update.version_number)
        draft = dict(record.evaluation_draft)
        agents = [dict(agent) for agent in draft.get("agents") or []]
        by_agent = {agent.get("agent"): agent for agent in agents}
        for incoming in update.agents:
            current = by_agent.get(incoming.agent)
            if current is None:
                raise ValueError(f"Unknown agent {incoming.agent}")
            criteria = [dict(row) for row in current.get("criteria") or []]
            by_id = {row.get("criterion_id"): row for row in criteria}
            for edit in incoming.criteria:
                row = by_id.get(edit.criterion_id)
                if row is None:
                    raise ValueError(f"Unknown criterion {edit.criterion_id}")
                row["score"] = edit.score
                row["reason"] = edit.reason.strip()
            current["criteria"] = criteria
        draft["agents"] = agents
        draft["overall_score"] = _overall_from_agents(agents)
        draft["coverage"] = _coverage_from_agents(agents)
        # From the AI's own answer, so a reason comes back when the score is taken away again.
        version = find_version(self._session, record, record.current_version)
        reasons = ((version and version.ai_result) or draft).get("review_reasons")
        if reasons is not None:  # an older draft has no reasons and keeps its flag
            draft["review_reasons"] = _open_reasons(reasons, agents)
            draft["review_required"] = bool(draft["review_reasons"])
        draft["manually_edited"] = True
        record.evaluation_draft = draft
        save_current(self._session, record)
        self._session.commit()
        return self._review_data(record)

    def rerun_evaluation(
        self, *, actor: User, call_id: uuid.UUID, call_type: str | None = None
    ) -> CallStatusRead:
        from app.core.config import get_settings
        from app.services.evaluation_queue import ConflictEvaluatingError, reset_job_for_rerun

        settings = get_settings()
        if not settings.aip_enabled:
            raise ConflictError("Evaluation service is not configured")
        record = self._get_record(actor, call_id)
        status = self._status_from_stt(record)
        if status.stage is CallStage.FAILED and record.evaluation_phase != EvaluationPhase.FAILED.value:
            raise ConflictError("Transcription failed; evaluation cannot start")
        if record.evaluation_phase == EvaluationPhase.EVALUATING.value:
            raise ConflictError("Evaluation is already running")
        transcript = self.corrected_transcript(record)
        if not transcript.segments and not transcript.transcript_text:
            raise ConflictError("Transcription is not complete")
        try:
            reset_job_for_rerun(self._session, record)
        except ConflictEvaluatingError:
            raise ConflictError("Evaluation is already running") from None
        save_current(self._session, record)
        # After save_current: the version before this evaluation keeps its own selection.
        if call_type is not None:
            record.selected_call_type = call_type
        self._drop_automatic_transcript_edits(record)
        record.evaluation_phase = EvaluationPhase.EVALUATING.value
        record.evaluation_error = None
        self._session.commit()
        self._session.refresh(record)
        return self._status(record, self._fetch_call(record))

    @staticmethod
    def _drop_automatic_transcript_edits(record: CallUpload) -> None:
        """Clear previous precheck spelling fixes so a rerun can correct the original STT again."""
        draft = record.evaluation_draft if isinstance(record.evaluation_draft, dict) else {}
        automatic: dict[str, str] = {}
        for item in draft.get("transcript_corrections") or []:
            if not isinstance(item, dict):
                continue
            segment_id = item.get("segment_id")
            text = item.get("text")
            if isinstance(segment_id, str) and isinstance(text, str) and text.strip():
                automatic[segment_id] = text.strip()
        kept = {
            segment_id: text
            for segment_id, text in dict(record.transcript_text_edits or {}).items()
            if not (
                isinstance(text, str)
                and automatic.get(segment_id) == text.strip()
            )
        }
        record.transcript_text_edits = kept or None

    def _locked_record(self, actor: User, call_id: uuid.UUID) -> CallUpload:
        record = self._session.scalar(
            select(CallUpload)
            .where(CallUpload.call_id == call_id, CallUpload.company_id == actor.company_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if record is None:
            raise NotFoundError("Call not found")
        return record

    @staticmethod
    def _apply_transcript_edits(raw: CallTranscriptRead, record: CallUpload) -> CallTranscriptRead:
        if record.corrected_transcription_id != raw.transcription_id:
            return raw
        speakers = record.speaker_corrections or {}
        texts = record.transcript_text_edits or {}
        if not speakers and not texts:
            return raw
        segments = [
            segment.model_copy(update={
                **({"speaker": speakers[segment.segment_id]} if segment.segment_id in speakers else {}),
                **({"text": texts[segment.segment_id]} if segment.segment_id in texts else {}),
            })
            for segment in raw.segments
        ]
        return raw.model_copy(update={
            "segments": segments,
            "transcript_text": " ".join(segment.text for segment in segments),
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

    def authorize_recording(self, actor: User, call_id: uuid.UUID) -> None:
        self._get_record(actor, call_id)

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
            error_message = record.evaluation_error
        return CallStatusRead(
            call_id=record.call_id,
            correlation_id=record.correlation_id,
            original_filename=record.original_filename,
            representative_id=record.representative_id,
            representative_name=record.representative_name,
            product_id=record.product_id,
            call_date=record.call_date,
            stage=stage,
            is_terminal=stage in TERMINAL_STAGES,
            error_message=error_message,
            uploaded_at=record.created_at,
            updated_at=call.get("updated_at"),
        )

    @staticmethod
    def _list_item(record: CallUpload, published_score: float | None = None) -> CallListItem:
        draft = record.evaluation_draft if isinstance(record.evaluation_draft, dict) else {}
        score = draft.get("overall_score")
        call_type = draft.get("call_type")
        ready = (
            record.evaluation_phase == EvaluationPhase.COMPLETE.value
            and draft.get("call_id") == str(record.call_id)
            and isinstance(draft.get("transcript"), dict)
            and isinstance(draft["transcript"].get("segments"), list)
            and isinstance(draft.get("agents"), list)
            # No agent at all is a result too: the call has no type, or only announcements.
            and (not draft["agents"] or any(
                isinstance(agent, dict) and agent.get("criteria") for agent in draft["agents"]
            ))
        )
        return CallListItem(
            call_id=record.call_id,
            correlation_id=record.correlation_id,
            original_filename=record.original_filename,
            representative_id=record.representative_id,
            representative_name=record.representative_name,
            product_id=record.product_id,
            uploaded_at=record.created_at,
            evaluation_phase=EvaluationPhase(record.evaluation_phase),
            overall_score=float(score) if isinstance(score, (int, float)) else None,
            published_score=published_score,
            call_type=str(call_type) if isinstance(call_type, str) else None,
            review_required=bool(draft.get("review_required")),
            scorecard_ready=ready,
            error_message=record.evaluation_error,
        )


def _overall_from_agents(agents: list[dict]) -> float | None:
    """SoW: 100 x sum(weight x score / 5) / sum(assessed weights). Old drafts have no weight."""
    assessed = [
        (float(row.get("weight") or 1.0), float(row["score"]))
        for agent in agents
        for row in agent.get("criteria") or []
        if isinstance(row.get("score"), (int, float))
    ]
    if not assessed:
        return None
    total = sum(weight for weight, _ in assessed)
    return round(100.0 * sum(weight * score / 5.0 for weight, score in assessed) / total, 2)


def _coverage_from_agents(agents: list[dict]) -> float | None:
    """The share of the criterion weights that has a score, in percent."""
    rows = [
        (float(row.get("weight") or 1.0), isinstance(row.get("score"), (int, float)))
        for agent in agents
        for row in agent.get("criteria") or []
    ]
    total = sum(weight for weight, _ in rows)
    return round(100.0 * sum(weight for weight, scored in rows if scored) / total, 2) if total else None


def _open_reasons(reasons: list[dict], agents: list[dict]) -> list[dict]:
    """The review reasons that are left. A person settles a criterion by giving it a score, and an
    agent without a result by scoring all its criteria."""
    scored = {
        (agent.get("agent"), row.get("criterion_id")): isinstance(row.get("score"), (int, float))
        for agent in agents
        for row in agent.get("criteria") or []
    }

    def settled(reason: dict) -> bool:
        about = [
            done for (agent, criterion), done in scored.items()
            if agent == reason.get("agent") and reason.get("criterion_id") in (None, criterion)
        ]
        return bool(about) and all(about)

    return [reason for reason in reasons if not settled(reason)]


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
