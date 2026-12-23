import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.api.deps import get_stt_client
from app.main import app
from app.models import CallUpload, Company, User, UserRole
from app.repositories.user_repository import UserRepository
from app.services.stt_client import CORRELATION_HEADER, SttClient

MP3_BYTES = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x64" + b"\x00" * 64


class FakeStt:
    """In-memory stand-in for the STT Service call endpoints."""

    def __init__(self) -> None:
        self.calls: dict[str, dict[str, Any]] = {}
        self.requests: list[httpx.Request] = []
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        parts = request.url.path.strip("/").split("/")
        if request.method == "POST" and parts == ["calls"]:
            if b'filename="bad.wav"' in request.content:
                return httpx.Response(415, json={"detail": "File content is not a valid WAV stream"})
            call_id = str(uuid.uuid4())
            now = datetime.now(timezone.utc).isoformat()
            self.calls[call_id] = {
                "id": call_id,
                "processing_status": "pending",
                "transcriptions": [],
                "created_at": now,
                "updated_at": now,
            }
            return httpx.Response(201, json=self.calls[call_id])
        call = self.calls.get(parts[1]) if len(parts) >= 2 else None
        if call is None:
            return httpx.Response(404, json={"detail": "Call not found"})
        if len(parts) == 2:
            return httpx.Response(200, json=call)
        if call["processing_status"] == "completed":
            return httpx.Response(
                200,
                json={
                    "call_id": call["id"],
                    "transcription_id": call.get("transcription_id", str(uuid.uuid4())),
                    "transcript_text": "Merhaba, Ege Mavi Otel.",
                    "language": "tr",
                    "created_at": call["updated_at"],
                    "updated_at": call["updated_at"],
                    "segments": call.get("segments", []),
                },
            )
        error = call["transcriptions"][-1]["error_message"] if call["transcriptions"] else None
        return httpx.Response(
            409,
            json={
                "detail": {
                    "message": "Transcription is not ready yet",
                    "call_id": call["id"],
                    "processing_status": call["processing_status"],
                    "error_message": error,
                }
            },
        )

    def set_status(self, call_id: uuid.UUID | str, status: str, error: str | None = None) -> None:
        call = self.calls[str(call_id)]
        call["processing_status"] = status
        if error:
            call["transcriptions"].append(
                {"error_message": error, "created_at": datetime.now(timezone.utc).isoformat()}
            )


@pytest.fixture
def stt() -> Iterator[FakeStt]:
    fake = FakeStt()
    app.dependency_overrides[get_stt_client] = lambda: SttClient(
        "http://stt.test", timeout=5, transport=httpx.MockTransport(fake)
    )
    yield fake
    app.dependency_overrides.pop(get_stt_client, None)


@contextmanager
def acting_as(user: User) -> Iterator[None]:
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def seed_users(db_session: Session, company_name: str = "Ege Mavi Otel") -> dict[UserRole, User]:
    company = Company(name=company_name)
    db_session.add(company)
    db_session.flush()
    repository = UserRepository(db_session)
    slug = company_name.lower().replace(" ", "")
    users = {
        role: repository.add(
            email=f"{role.value}@{slug}.example",
            full_name=role.value,
            password="guclu-parola-1",
            role=role,
            company_id=None if role is UserRole.SUPER_ADMIN else company.id,
        )
        for role in UserRole
        if role is not UserRole.SUPER_ADMIN or not db_session.scalar(
            select(User).where(User.role == UserRole.SUPER_ADMIN)
        )
    }
    db_session.commit()
    for user in users.values():
        user.test_representative_id = users[UserRole.OPERATOR].id
    return users


def upload(client: TestClient, filename: str = "call-001.mp3", content: bytes = MP3_BYTES, **data: str):
    actor = app.dependency_overrides.get(get_current_user)
    if actor:
        data.setdefault("representative_id", str(actor().test_representative_id))
    return client.post(
        "/calls",
        files={"audio": (filename, content, "audio/mpeg")},
        data=data,
    )


@pytest.mark.parametrize("role", [UserRole.COMPANY_ADMIN, UserRole.HR])
def test_upload_creates_call_with_correlation_id(
    client: TestClient, db_session: Session, stt: FakeStt, role: UserRole
) -> None:
    actor = seed_users(db_session)[role]

    with acting_as(actor):
        response = upload(client, external_call_id="pbx-42", caller_number="+905551234567")

    assert response.status_code == 201
    body = response.json()
    assert body["stage"] == "uploaded"
    assert body["is_terminal"] is False
    assert body["original_filename"] == "call-001.mp3"
    assert body["error_message"] is None
    correlation_id = uuid.UUID(body["correlation_id"])

    request = stt.requests[-1]
    assert request.headers[CORRELATION_HEADER] == str(correlation_id)
    assert b'name="correlation_id"' in request.content
    assert str(correlation_id).encode() in request.content
    assert b"pbx-42" in request.content

    record = db_session.get(CallUpload, uuid.UUID(body["call_id"]))
    assert record is not None
    assert record.correlation_id == correlation_id
    assert record.company_id == actor.company_id
    assert record.uploaded_by_id == actor.id
    assert body["representative_id"] == str(actor.test_representative_id)
    assert body["representative_name"] == "operator"


def test_status_follows_stt_until_transcribed(
    client: TestClient, db_session: Session, stt: FakeStt
) -> None:
    actor = seed_users(db_session)[UserRole.HR]
    with acting_as(actor):
        call_id = upload(client).json()["call_id"]

        stt.set_status(call_id, "processing")
        processing = client.get(f"/calls/{call_id}").json()
        transcript_pending = client.get(f"/calls/{call_id}/transcript")

        stt.set_status(call_id, "completed")
        done = client.get(f"/calls/{call_id}").json()
        transcript = client.get(f"/calls/{call_id}/transcript")

    assert processing["stage"] == "transcribing"
    assert processing["is_terminal"] is False
    assert transcript_pending.status_code == 409
    assert transcript_pending.json()["detail"]["stage"] == "transcribing"
    assert done["stage"] == "transcribed"
    assert done["is_terminal"] is False
    assert transcript.status_code == 200
    assert transcript.json()["transcript_text"] == "Merhaba, Ege Mavi Otel."
    assert transcript.json()["correlation_id"] == done["correlation_id"]


def test_failed_transcription_reports_error_summary(
    client: TestClient, db_session: Session, stt: FakeStt
) -> None:
    actor = seed_users(db_session)[UserRole.COMPANY_ADMIN]
    with acting_as(actor):
        call_id = upload(client).json()["call_id"]
        stt.set_status(call_id, "failed", error="Audio file not found")
        status_body = client.get(f"/calls/{call_id}").json()
        transcript = client.get(f"/calls/{call_id}/transcript")

    assert status_body["stage"] == "failed"
    assert status_body["is_terminal"] is True
    assert status_body["error_message"] == "Audio file not found"
    assert transcript.status_code == 409
    assert transcript.json()["detail"] == {
        "message": "Transcription failed",
        "stage": "failed",
        "error_message": "Audio file not found",
    }


def test_stt_validation_error_is_passed_through_without_recording_call(
    client: TestClient, db_session: Session, stt: FakeStt
) -> None:
    actor = seed_users(db_session)[UserRole.HR]
    with acting_as(actor):
        response = upload(client, filename="bad.wav")

    assert response.status_code == 415
    assert response.json()["detail"] == "File content is not a valid WAV stream"
    assert db_session.scalars(select(CallUpload)).all() == []


def test_oversize_and_empty_files_are_rejected_before_stt(
    client: TestClient, db_session: Session, stt: FakeStt, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAX_UPLOAD_SIZE_MB", "1")
    from app.core.config import get_settings

    get_settings.cache_clear()
    actor = seed_users(db_session)[UserRole.HR]
    try:
        with acting_as(actor):
            too_big = upload(client, content=MP3_BYTES + b"\x00" * (1024 * 1024))
            empty = upload(client, content=b"")
    finally:
        get_settings.cache_clear()

    assert too_big.status_code == 413
    assert empty.status_code == 422
    assert stt.requests == []


def test_invalid_metadata_returns_422(
    client: TestClient, db_session: Session, stt: FakeStt
) -> None:
    actor = seed_users(db_session)[UserRole.HR]
    with acting_as(actor):
        response = upload(client, caller_number="9" * 65)

    assert response.status_code == 422
    assert stt.requests == []


def test_unreachable_stt_returns_502(
    client: TestClient, db_session: Session, stt: FakeStt
) -> None:
    actor = seed_users(db_session)[UserRole.HR]
    stt.down = True
    with acting_as(actor):
        response = upload(client)

    assert response.status_code == 502
    assert db_session.scalars(select(CallUpload)).all() == []


def test_other_company_cannot_see_call(
    client: TestClient, db_session: Session, stt: FakeStt
) -> None:
    owner = seed_users(db_session, "Ege Mavi Otel")[UserRole.HR]
    stranger = seed_users(db_session, "Kapadokya Konak")[UserRole.COMPANY_ADMIN]
    with acting_as(owner):
        call_id = upload(client).json()["call_id"]

    with acting_as(stranger):
        assert client.get(f"/calls/{call_id}").status_code == 404
        assert client.get(f"/calls/{call_id}/transcript").status_code == 404


def test_unknown_call_returns_404(
    client: TestClient, db_session: Session, stt: FakeStt
) -> None:
    actor = seed_users(db_session)[UserRole.HR]
    with acting_as(actor):
        response = client.get(f"/calls/{uuid.uuid4()}")

    assert response.status_code == 404
    assert stt.requests == []


@pytest.mark.parametrize("role", [UserRole.OPERATOR, UserRole.SUPER_ADMIN])
def test_roles_without_upload_permission_are_forbidden(
    client: TestClient, db_session: Session, stt: FakeStt, role: UserRole
) -> None:
    actor = seed_users(db_session)[role]
    with acting_as(actor):
        assert upload(client).status_code == 403
        assert client.get(f"/calls/{uuid.uuid4()}").status_code == 403
    assert stt.requests == []


def test_correlation_status_follows_evaluation_stub(
    client: TestClient, db_session: Session, stt: FakeStt, caplog
) -> None:
    actor = seed_users(db_session)[UserRole.HR]
    with acting_as(actor):
        with caplog.at_level(logging.INFO):
            uploaded = upload(client).json()
        call_id = uploaded["call_id"]
        correlation_id = uploaded["correlation_id"]

        stt.set_status(call_id, "completed")
        transcribed = client.get(f"/calls/correlation/{correlation_id}").json()
        evaluating = client.post(f"/calls/{call_id}/evaluation", json={}).json()
        complete = client.post(f"/calls/{call_id}/evaluation", json={}).json()

    assert transcribed["stage"] == "transcribed"
    assert transcribed["correlation_id"] == correlation_id
    assert evaluating["stage"] == "evaluating"
    assert evaluating["is_terminal"] is False
    assert complete["stage"] == "evaluation_complete"
    assert complete["is_terminal"] is True
    assert complete["error_message"] is None
    assert any(
        getattr(record, "correlation_id", None) == correlation_id for record in caplog.records
    )


def test_unknown_correlation_id_returns_404(
    client: TestClient, db_session: Session, stt: FakeStt
) -> None:
    actor = seed_users(db_session)[UserRole.COMPANY_ADMIN]
    with acting_as(actor):
        response = client.get(f"/calls/correlation/{uuid.uuid4()}")

    assert response.status_code == 404
    assert stt.requests == []


def test_other_company_correlation_id_returns_404(
    client: TestClient, db_session: Session, stt: FakeStt
) -> None:
    owner = seed_users(db_session, "Ege Mavi Otel")[UserRole.HR]
    stranger = seed_users(db_session, "Kapadokya Konak")[UserRole.COMPANY_ADMIN]
    with acting_as(owner):
        correlation_id = upload(client).json()["correlation_id"]

    with acting_as(stranger):
        assert client.get(f"/calls/correlation/{correlation_id}").status_code == 404


def test_evaluation_failure_has_error_summary(
    client: TestClient, db_session: Session, stt: FakeStt
) -> None:
    actor = seed_users(db_session)[UserRole.COMPANY_ADMIN]
    with acting_as(actor):
        call_id = upload(client).json()["call_id"]
        stt.set_status(call_id, "completed")
        client.post(f"/calls/{call_id}/evaluation", json={})
        missing = client.post(
            f"/calls/{call_id}/evaluation",
            json={"fail": True},
        )
        failed = client.post(
            f"/calls/{call_id}/evaluation",
            json={"fail": True, "error_message": "AIP rubric missing"},
        )

    assert failed.status_code == 200
    assert failed.json()["stage"] == "failed"
    assert failed.json()["error_message"] == "AIP rubric missing"
    assert failed.json()["is_terminal"] is True
    assert missing.status_code == 422


def test_evaluation_before_transcript_is_conflict(
    client: TestClient, db_session: Session, stt: FakeStt
) -> None:
    actor = seed_users(db_session)[UserRole.HR]
    with acting_as(actor):
        call_id = upload(client).json()["call_id"]
        response = client.post(f"/calls/{call_id}/evaluation", json={})

    assert response.status_code == 409


def test_unauthenticated_upload_returns_401(client: TestClient, stt: FakeStt) -> None:
    response = upload(client)

    assert response.status_code == 401
    assert response.headers.get("www-authenticate") == "Bearer"
    assert stt.requests == []


@pytest.mark.parametrize("role", [UserRole.COMPANY_ADMIN, UserRole.HR])
def test_list_calls_returns_company_scorecards(
    client: TestClient, db_session: Session, stt: FakeStt, role: UserRole
) -> None:
    actor = seed_users(db_session)[role]
    with acting_as(actor):
        first = upload(client, filename="istanbul.wav").json()
        second = upload(client, filename="kaz.wav").json()
        record = db_session.get(CallUpload, uuid.UUID(second["call_id"]))
        assert record is not None
        record.evaluation_phase = "complete"
        record.evaluation_draft = {
            "call_id": second["call_id"],
            "call_type": "enquiry",
            "overall_score": 96,
            "agents": [{"criteria": [{"criterion_id": "COM1"}]}],
            "transcript": {"segments": []},
        }
        db_session.commit()
        listed = client.get("/calls")

    assert listed.status_code == 200
    body = listed.json()
    by_id = {item["call_id"]: item for item in body}
    assert set(by_id) == {first["call_id"], second["call_id"]}
    assert by_id[second["call_id"]]["original_filename"] == "kaz.wav"
    assert by_id[second["call_id"]]["evaluation_phase"] == "complete"
    assert by_id[second["call_id"]]["overall_score"] == 96
    assert by_id[second["call_id"]]["call_type"] == "enquiry"
    assert by_id[second["call_id"]]["scorecard_ready"] is True
    assert by_id[first["call_id"]]["scorecard_ready"] is False
    assert by_id[first["call_id"]]["overall_score"] is None
    assert [request.method for request in stt.requests] == ["POST", "POST"]


def test_list_calls_hides_other_company_rows(
    client: TestClient, db_session: Session, stt: FakeStt
) -> None:
    owner = seed_users(db_session, "Ege Mavi Otel")[UserRole.HR]
    stranger = seed_users(db_session, "Kapadokya Konak")[UserRole.COMPANY_ADMIN]
    with acting_as(owner):
        upload(client)
    with acting_as(stranger):
        listed = client.get("/calls")

    assert listed.status_code == 200
    assert listed.json() == []


@pytest.mark.parametrize("role", [UserRole.OPERATOR, UserRole.SUPER_ADMIN])
def test_list_calls_forbidden_for_other_roles(
    client: TestClient, db_session: Session, stt: FakeStt, role: UserRole
) -> None:
    actor = seed_users(db_session)[role]
    with acting_as(actor):
        assert client.get("/calls").status_code == 403


def test_unauthenticated_list_returns_401(client: TestClient, stt: FakeStt) -> None:
    response = client.get("/calls")
    assert response.status_code == 401
    assert stt.requests == []

@pytest.mark.parametrize("draft", [{}, {"agents": []}, {"call_id": "another-call"}])
def test_unusable_draft_is_not_ready(draft):
    record = CallUpload(call_id=uuid.uuid4(), correlation_id=uuid.uuid4(),
                        original_filename="test.wav", evaluation_phase="complete",
                        evaluation_draft=draft, created_at=datetime.now(timezone.utc))
    from app.services.call_service import CallService
    assert not CallService._list_item(record).scorecard_ready
