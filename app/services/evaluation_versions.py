"""Every evaluation of a call is a version. `call_uploads` holds the working copy of the current one."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.call_upload import CallUpload, EvaluationVersion
from app.schemas.call import EvaluationPhase
from app.services.tool_log import replace_tool_logs

# What a person can change after the evaluation, besides the draft itself.
MANUAL_FIELDS = (
    "corrected_transcription_id", "speaker_corrections", "transcript_text_edits", "selected_call_type",
)


def find_version(session: Session, record: CallUpload, number: int | None) -> EvaluationVersion | None:
    return session.scalar(
        select(EvaluationVersion).where(
            EvaluationVersion.call_id == record.call_id, EvaluationVersion.number == number
        )
    )


def all_versions(session: Session, record: CallUpload) -> list[EvaluationVersion]:
    """Newest first."""
    return list(session.scalars(
        select(EvaluationVersion)
        .where(EvaluationVersion.call_id == record.call_id)
        .order_by(EvaluationVersion.number.desc())
    ))


def _add(session: Session, record: CallUpload, ai_result: dict | None) -> None:
    last = session.scalar(
        select(func.max(EvaluationVersion.number)).where(EvaluationVersion.call_id == record.call_id)
    )
    record.current_version = (last or 0) + 1
    session.add(EvaluationVersion(
        call_id=record.call_id,
        number=record.current_version,
        ai_result=ai_result,
        draft=record.evaluation_draft,
        **{name: getattr(record, name) for name in MANUAL_FIELDS},
    ))
    session.flush()


def add_evaluation(session: Session, record: CallUpload) -> None:
    """Store the result the AI just gave as a new version and make it the current one."""
    _add(session, record, ai_result=record.evaluation_draft)


def save_current(session: Session, record: CallUpload) -> None:
    """Copy the working copy into the current version."""
    if record.evaluation_phase != EvaluationPhase.COMPLETE.value or not record.evaluation_draft:
        return
    version = find_version(session, record, record.current_version)
    if version is None:  # evaluated before versions existed
        edited = bool(record.evaluation_draft.get("manually_edited"))
        _add(session, record, ai_result=None if edited else record.evaluation_draft)
        return
    version.draft = record.evaluation_draft
    for name in MANUAL_FIELDS:
        setattr(version, name, getattr(record, name))


def use_version(session: Session, record: CallUpload, version: EvaluationVersion) -> None:
    """Make this version the current one, with its manual fields and tool calls."""
    record.current_version = version.number
    record.evaluation_draft = version.draft
    for name in MANUAL_FIELDS:
        setattr(record, name, getattr(version, name))
    record.evaluation_phase = EvaluationPhase.COMPLETE.value
    record.evaluation_error = None
    replace_tool_logs(session, record, version.draft.get("tool_calls") or [])


def evaluation_failed(session: Session, record: CallUpload, error: str) -> None:
    """Report the error. A call that already had a result keeps it."""
    version = find_version(session, record, record.current_version)
    if version is None:
        record.evaluation_phase = EvaluationPhase.FAILED.value
    else:
        use_version(session, record, version)
    record.evaluation_error = error
