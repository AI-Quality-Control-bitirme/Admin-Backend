import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.api.auth import require_roles
from app.api.deps import get_call_service
from app.core.config import Settings, get_settings
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.call import (
    CallListItem,
    CallStatusRead,
    CallTranscriptRead,
    CallUploadMetadata,
    EvaluationDraftUpdate,
    EvaluationRerun,
    EvaluationVersionRead,
    SpeakerCorrectionsUpdate,
    TranscriptEditsUpdate,
)
from app.services.call_service import CallService, TranscriptNotReadyError
from app.services.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UpstreamRejectedError,
    UpstreamUnavailableError,
)

router = APIRouter(prefix="/calls", tags=["calls"])

# Company Admins and HR (quality analysts / team leaders) upload recordings; Operators
# are the representatives being evaluated and Super Admins have no company.
require_call_manager = require_roles(UserRole.COMPANY_ADMIN, UserRole.HR)


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ForbiddenError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, NotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, UpstreamRejectedError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))


@router.post(
    "",
    response_model=CallStatusRead,
    status_code=status.HTTP_201_CREATED,
    description="Panel and external clients use Bearer authentication and the same multipart form. "
    "Use the returned call_id to track stage and correlation_id across services.",
    summary="Upload a call recording (MP3 or WAV) to the STT Service",
    responses={
        401: {"description": "Missing or invalid bearer token"},
        403: {"description": "Requires Company Admin or HR and an active Operator in the same company"},
        413: {"description": "File larger than MAX_UPLOAD_SIZE_MB"},
        415: {"description": "Unsupported or invalid audio file (reported by the STT Service)"},
        422: {"description": "Missing or empty file, or invalid metadata"},
        502: {"description": "STT Service unreachable or failed"},
    },
)
def upload_call(
    representative_id: Annotated[uuid.UUID, Form(description="Active Operator ID from GET /representatives")],
    audio: Annotated[UploadFile, File(description="Call recording in MP3 or WAV format")],
    product_id: Annotated[str, Form(description="OTA product id, e.g. IST-NYE")],
    external_call_id: Annotated[str | None, Form()] = None,
    caller_number: Annotated[str | None, Form()] = None,
    callee_number: Annotated[str | None, Form()] = None,
    call_date: Annotated[str | None, Form(description="Day of the call, YYYY-MM-DD")] = None,
    actor: User = Depends(require_call_manager),
    service: CallService = Depends(get_call_service),
    settings: Settings = Depends(get_settings),
) -> CallStatusRead:
    try:
        metadata = CallUploadMetadata(
            product_id=product_id.strip().upper(),
            external_call_id=external_call_id or None,
            caller_number=caller_number or None,
            callee_number=callee_number or None,
            call_date=call_date or None,
        )
    except ValidationError as exc:
        raise RequestValidationError(exc.errors(include_url=False)) from exc

    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    content = audio.file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"Upload exceeds maximum size of {settings.max_upload_size_mb} MB",
        )
    if not content:
        raise HTTPException(status_code=422, detail="Uploaded audio file is empty")

    try:
        return service.upload(
            actor=actor,
            representative_id=representative_id,
            filename=audio.filename or "recording.mp3",
            content_type=audio.content_type or "application/octet-stream",
            content=content,
            metadata=metadata,
        )
    except (
        ForbiddenError,
        UpstreamRejectedError,
        UpstreamUnavailableError,
    ) as exc:
        raise _http_error(exc) from exc


@router.get(
    "",
    response_model=list[CallListItem],
    summary="Company calls and past scorecards",
)
def list_calls(
    actor: User = Depends(require_call_manager),
    service: CallService = Depends(get_call_service),
) -> list[CallListItem]:
    try:
        return service.list_calls(actor=actor)
    except ForbiddenError as exc:
        raise _http_error(exc) from exc


@router.get(
    "/correlation/{correlation_id}",
    response_model=CallStatusRead,
    summary="Processing stage of an uploaded call, looked up by correlation id",
    responses={404: {"description": "Unknown correlation id, or another company's call"}},
)
def get_call_status_by_correlation(
    correlation_id: uuid.UUID,
    actor: User = Depends(require_call_manager),
    service: CallService = Depends(get_call_service),
) -> CallStatusRead:
    try:
        return service.get_status_by_correlation(actor=actor, correlation_id=correlation_id)
    except (ForbiddenError, NotFoundError, UpstreamUnavailableError) as exc:
        raise _http_error(exc) from exc


@router.get(
    "/{call_id}",
    response_model=CallStatusRead,
    summary="Processing stage of an uploaded call",
)
def get_call_status(
    call_id: uuid.UUID,
    actor: User = Depends(require_call_manager),
    service: CallService = Depends(get_call_service),
) -> CallStatusRead:
    try:
        return service.get_status(actor=actor, call_id=call_id)
    except (ForbiddenError, NotFoundError, UpstreamUnavailableError) as exc:
        raise _http_error(exc) from exc


@router.patch(
    "/{call_id}/transcript/speakers",
    response_model=CallTranscriptRead,
    summary="Save analyst corrections to the transcript speaker roles",
)
def correct_speaker_roles(
    call_id: uuid.UUID,
    payload: SpeakerCorrectionsUpdate,
    actor: User = Depends(require_call_manager),
    service: CallService = Depends(get_call_service),
) -> CallTranscriptRead:
    try:
        return service.save_speaker_corrections(actor=actor, call_id=call_id, update=payload)
    except (ConflictError, TranscriptNotReadyError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ForbiddenError, NotFoundError, UpstreamUnavailableError) as exc:
        raise _http_error(exc) from exc


@router.patch(
    "/{call_id}/transcript",
    response_model=CallTranscriptRead,
    summary="Save company admin or HR transcript edits",
)
def save_transcript_edits(
    call_id: uuid.UUID,
    payload: TranscriptEditsUpdate,
    actor: User = Depends(require_call_manager),
    service: CallService = Depends(get_call_service),
) -> CallTranscriptRead:
    try:
        return service.save_transcript_edits(actor=actor, call_id=call_id, update=payload)
    except (ConflictError, TranscriptNotReadyError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ForbiddenError, NotFoundError, UpstreamUnavailableError) as exc:
        raise _http_error(exc) from exc


@router.get("/{call_id}/audio", response_class=FileResponse)
def call_audio(
    call_id: uuid.UUID,
    actor: User = Depends(require_call_manager),
    service: CallService = Depends(get_call_service),
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    try:
        service.authorize_recording(actor, call_id)
    except (ForbiddenError, NotFoundError) as exc:
        raise _http_error(exc) from exc
    if settings.recording_dir:
        for extension, mime in (("wav", "audio/wav"), ("mp3", "audio/mpeg")):
            path = Path(settings.recording_dir) / f"{call_id}.{extension}"
            if path.is_file() and not path.is_symlink():
                return FileResponse(path, media_type=mime, headers={"Cache-Control": "private, no-store"})
    raise HTTPException(status_code=404, detail="Recording not found")


@router.get(
    "/{call_id}/evaluation/draft",
    summary="Draft scorecard for a completed evaluation",
)
def get_evaluation_draft(
    call_id: uuid.UUID,
    actor: User = Depends(require_call_manager),
    service: CallService = Depends(get_call_service),
) -> dict:
    try:
        return service.get_evaluation_draft(actor=actor, call_id=call_id)
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ForbiddenError, NotFoundError, UpstreamUnavailableError) as exc:
        raise _http_error(exc) from exc


@router.get(
    "/{call_id}/evaluation/tools",
    summary="OTA tool calls made while evaluating the call",
)
def get_evaluation_tools(
    call_id: uuid.UUID,
    actor: User = Depends(require_call_manager),
    service: CallService = Depends(get_call_service),
) -> dict:
    try:
        return service.get_evaluation_tools(actor=actor, call_id=call_id)
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ForbiddenError, NotFoundError, UpstreamUnavailableError) as exc:
        raise _http_error(exc) from exc


@router.put(
    "/{call_id}/evaluation/draft",
    summary="Save manual scorecard edits",
)
def save_evaluation_draft(
    call_id: uuid.UUID,
    payload: EvaluationDraftUpdate,
    actor: User = Depends(require_call_manager),
    service: CallService = Depends(get_call_service),
) -> dict:
    try:
        return service.save_evaluation_draft(actor=actor, call_id=call_id, update=payload)
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ForbiddenError, NotFoundError, UpstreamUnavailableError) as exc:
        raise _http_error(exc) from exc


@router.get(
    "/{call_id}/evaluation/versions",
    response_model=list[EvaluationVersionRead],
    summary="Every evaluation of the call, newest first",
)
def list_evaluation_versions(
    call_id: uuid.UUID,
    actor: User = Depends(require_call_manager),
    service: CallService = Depends(get_call_service),
) -> list[EvaluationVersionRead]:
    try:
        return service.list_evaluation_versions(actor=actor, call_id=call_id)
    except (ForbiddenError, NotFoundError) as exc:
        raise _http_error(exc) from exc


@router.get(
    "/{call_id}/evaluation/versions/{number}",
    summary="One evaluation of the call, in the shape of the draft scorecard",
)
def get_evaluation_version(
    call_id: uuid.UUID,
    number: int,
    actor: User = Depends(require_call_manager),
    service: CallService = Depends(get_call_service),
) -> dict:
    try:
        return service.get_evaluation_version(actor=actor, call_id=call_id, number=number)
    except (ForbiddenError, NotFoundError, UpstreamUnavailableError) as exc:
        raise _http_error(exc) from exc


@router.post(
    "/{call_id}/evaluation/versions/{number}/use",
    summary="Make an earlier evaluation the current one",
)
def use_evaluation_version(
    call_id: uuid.UUID,
    number: int,
    actor: User = Depends(require_call_manager),
    service: CallService = Depends(get_call_service),
) -> dict:
    try:
        return service.use_evaluation_version(actor=actor, call_id=call_id, number=number)
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ForbiddenError, NotFoundError, UpstreamUnavailableError) as exc:
        raise _http_error(exc) from exc


@router.post(
    "/{call_id}/evaluation/rerun",
    response_model=CallStatusRead,
    summary="Re-run evaluation from the current transcript",
)
def rerun_evaluation(
    call_id: uuid.UUID,
    payload: EvaluationRerun | None = None,
    actor: User = Depends(require_call_manager),
    service: CallService = Depends(get_call_service),
) -> CallStatusRead:
    try:
        return service.rerun_evaluation(
            actor=actor, call_id=call_id, call_type=payload.call_type if payload else None
        )
    except (ConflictError, TranscriptNotReadyError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ForbiddenError, NotFoundError, UpstreamUnavailableError) as exc:
        raise _http_error(exc) from exc


@router.get(
    "/{call_id}/transcript",
    response_model=CallTranscriptRead,
    summary="Transcript of an uploaded call",
    responses={
        404: {"description": "Unknown call, or the call has no transcript"},
        409: {"description": "Transcript is not ready yet, or transcription failed"},
    },
)
def get_call_transcript(
    call_id: uuid.UUID,
    actor: User = Depends(require_call_manager),
    service: CallService = Depends(get_call_service),
) -> CallTranscriptRead:
    try:
        return service.get_transcript(actor=actor, call_id=call_id)
    except TranscriptNotReadyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": exc.message,
                "stage": exc.stage.value,
                "error_message": exc.error_message,
            },
        ) from exc
    except (ForbiddenError, NotFoundError, UpstreamUnavailableError) as exc:
        raise _http_error(exc) from exc
