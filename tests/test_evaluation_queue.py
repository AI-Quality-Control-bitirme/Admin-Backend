import json
import uuid
from collections.abc import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.main import app
from app.models import CallUpload, EvaluationJob
from app.services.evaluation_queue import (
    JOB_COMPLETED,
    JOB_FAILED,
    JOB_PENDING,
    run_pending_jobs_once,
    set_aip_transport_for_tests,
)
from app.services.stt_client import CORRELATION_HEADER
from tests.test_calls import MP3_BYTES, FakeStt, acting_as, seed_users, stt  # noqa: F401

DRAFT_BODY = {
    "call_type": "enquiry",
    "overall_score": 88.0,
    "agents": [
        {
            "agent": "communication",
            "criteria": [{"criterion_id": "COM1", "score": 5, "reason": "ok"}],
        }
    ],
}


class FakeAip:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.failures_remaining = 0
        self.down = False
        self.body = DRAFT_BODY

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        if self.failures_remaining > 0:
            self.failures_remaining -= 1
            return httpx.Response(503, text="AIP overloaded")
        return httpx.Response(200, json=self.body)


@pytest.fixture
def aip(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeAip]:
    monkeypatch.setenv("AIP_SERVICE_URL", "http://aip.test")
    get_settings.cache_clear()
    fake = FakeAip()
    set_aip_transport_for_tests(httpx.MockTransport(fake))
    yield fake
    set_aip_transport_for_tests(None)
    get_settings.cache_clear()


@pytest.fixture
def client_with_aip(db_session: Session, stt: FakeStt, aip: FakeAip) -> Iterator[TestClient]:
    from app.db.session import get_db

    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _complete_stt(stt: FakeStt, call_id: str) -> None:
    stt.set_status(call_id, "completed")
    call = stt.calls[call_id]
    call.setdefault(
        "segments",
        [
            {
                "segment_id": "seg-1",
                "speaker": "representative",
                "start_ms": 0,
                "end_ms": 1000,
                "text": "Merhaba",
            }
        ],
    )


def test_transcript_ready_enqueues_once_and_dedups(
    client_with_aip: TestClient, db_session: Session, stt: FakeStt, aip: FakeAip
) -> None:
    from app.models.enums import UserRole

    actor = seed_users(db_session)[UserRole.HR]
    with acting_as(actor):
        call_id = client_with_aip.post(
            "/calls",
            files={"audio": ("call.mp3", MP3_BYTES, "audio/mpeg")},
            data={"representative_id": str(actor.test_representative_id), "product_id": "IST-NYE"},
        ).json()["call_id"]
        _complete_stt(stt, call_id)
        first = client_with_aip.get(f"/calls/{call_id}").json()
        second = client_with_aip.get(f"/calls/{call_id}").json()

    assert first["stage"] == "evaluating"
    assert second["stage"] == "evaluating"
    jobs = db_session.scalars(select(EvaluationJob)).all()
    assert len(jobs) == 1
    assert jobs[0].status == JOB_PENDING
    assert jobs[0].correlation_id == uuid.UUID(first["correlation_id"])


def test_worker_completes_with_correlation_id_on_aip_request(
    client_with_aip: TestClient, db_session: Session, stt: FakeStt, aip: FakeAip
) -> None:
    from app.models.enums import UserRole

    actor = seed_users(db_session)[UserRole.HR]
    with acting_as(actor):
        body = client_with_aip.post(
            "/calls",
            files={"audio": ("call.mp3", MP3_BYTES, "audio/mpeg")},
            data={"representative_id": str(actor.test_representative_id), "product_id": "IST-NYE"},
        ).json()
        call_id = body["call_id"]
        correlation_id = body["correlation_id"]
        _complete_stt(stt, call_id)
        client_with_aip.get(f"/calls/{call_id}")
        run_pending_jobs_once(session=db_session)
        status = client_with_aip.get(f"/calls/{call_id}").json()

    assert status["stage"] == "evaluation_complete"
    assert status["is_terminal"] is True
    assert len(aip.requests) == 1
    request = aip.requests[0]
    assert request.headers[CORRELATION_HEADER] == correlation_id
    payload = json.loads(request.content)
    assert payload["correlation_id"] == correlation_id
    assert payload["product_id"] == "IST-NYE"
    job = db_session.get(EvaluationJob, uuid.UUID(call_id))
    assert job is not None
    assert job.status == JOB_COMPLETED
    assert job.correlation_id == uuid.UUID(correlation_id)
    record = db_session.get(CallUpload, uuid.UUID(call_id))
    assert record is not None
    assert record.evaluation_draft is not None
    assert record.evaluation_draft["overall_score"] == 88.0


def test_transient_aip_failures_retry_then_scorecard(
    client_with_aip: TestClient, db_session: Session, stt: FakeStt, aip: FakeAip
) -> None:
    from app.models.enums import UserRole

    aip.failures_remaining = 2
    actor = seed_users(db_session)[UserRole.HR]
    with acting_as(actor):
        call_id = client_with_aip.post(
            "/calls",
            files={"audio": ("call.mp3", MP3_BYTES, "audio/mpeg")},
            data={"representative_id": str(actor.test_representative_id), "product_id": "IST-NYE"},
        ).json()["call_id"]
        _complete_stt(stt, call_id)
        client_with_aip.get(f"/calls/{call_id}")
    run_pending_jobs_once(session=db_session)
    run_pending_jobs_once(session=db_session)
    run_pending_jobs_once(session=db_session)

    with acting_as(actor):
        status = client_with_aip.get(f"/calls/{call_id}").json()
    assert status["stage"] == "evaluation_complete"
    assert len(aip.requests) == 3
    job = db_session.get(EvaluationJob, uuid.UUID(call_id))
    assert job is not None
    assert job.attempt_count == 3
    assert job.status == JOB_COMPLETED


def test_three_failures_mark_call_failed(
    client_with_aip: TestClient, db_session: Session, stt: FakeStt, aip: FakeAip
) -> None:
    from app.models.enums import UserRole

    aip.failures_remaining = 10
    actor = seed_users(db_session)[UserRole.HR]
    with acting_as(actor):
        call_id = client_with_aip.post(
            "/calls",
            files={"audio": ("call.mp3", MP3_BYTES, "audio/mpeg")},
            data={"representative_id": str(actor.test_representative_id), "product_id": "IST-NYE"},
        ).json()["call_id"]
        _complete_stt(stt, call_id)
        client_with_aip.get(f"/calls/{call_id}")

    for _ in range(3):
        run_pending_jobs_once(session=db_session)

    with acting_as(actor):
        status = client_with_aip.get(f"/calls/{call_id}").json()
    assert status["stage"] == "failed"
    assert status["error_message"]
    assert "503" in status["error_message"] or "HTTP" in status["error_message"]
    job = db_session.get(EvaluationJob, uuid.UUID(call_id))
    assert job is not None
    assert job.status == JOB_FAILED
    assert job.attempt_count == 3


def test_precheck_spelling_fixes_are_stored_on_the_transcript(
    client_with_aip: TestClient, db_session: Session, stt: FakeStt, aip: FakeAip
) -> None:
    from app.models.enums import UserRole

    aip.body = {
        **DRAFT_BODY,
        "transcript_corrections": [
            {"segment_id": "seg-1", "original": "Adem Pira", "text": "Adempira"},
        ],
    }
    actor = seed_users(db_session)[UserRole.HR]
    with acting_as(actor):
        call_id = client_with_aip.post(
            "/calls",
            files={"audio": ("call.mp3", MP3_BYTES, "audio/mpeg")},
            data={"representative_id": str(actor.test_representative_id), "product_id": "IST-NYE"},
        ).json()["call_id"]
        _complete_stt(stt, call_id)
        stt.calls[call_id]["transcription_id"] = str(uuid.uuid4())
        stt.calls[call_id]["segments"][0]["text"] = "Adem Pira"
        client_with_aip.get(f"/calls/{call_id}")
        run_pending_jobs_once(session=db_session)
        draft = client_with_aip.get(f"/calls/{call_id}/evaluation/draft").json()
        transcript = client_with_aip.get(f"/calls/{call_id}/transcript").json()

    assert draft["transcript"]["segments"][0]["text"] == "Adempira"
    assert draft["transcript"]["segments"][0]["original_text"] == "Adem Pira"
    assert transcript["segments"][0]["text"] == "Adempira"
    record = db_session.get(CallUpload, uuid.UUID(call_id))
    assert record is not None
    assert record.transcript_text_edits == {"seg-1": "Adempira"}


def test_rerun_sends_original_stt_so_precheck_can_correct_again(
    client_with_aip: TestClient, db_session: Session, stt: FakeStt, aip: FakeAip
) -> None:
    from app.models.enums import UserRole

    aip.body = {
        **DRAFT_BODY,
        "transcript_corrections": [
            {"segment_id": "seg-1", "original": "Adem Pira", "text": "Adempira"},
        ],
    }
    actor = seed_users(db_session)[UserRole.HR]
    transcription_id = str(uuid.uuid4())
    with acting_as(actor):
        call_id = client_with_aip.post(
            "/calls",
            files={"audio": ("call.mp3", MP3_BYTES, "audio/mpeg")},
            data={"representative_id": str(actor.test_representative_id), "product_id": "IST-NYE"},
        ).json()["call_id"]
        _complete_stt(stt, call_id)
        stt.calls[call_id]["transcription_id"] = transcription_id
        stt.calls[call_id]["segments"][0]["text"] = "Adem Pira"
        client_with_aip.get(f"/calls/{call_id}")
        run_pending_jobs_once(session=db_session)
        saved = client_with_aip.patch(
            f"/calls/{call_id}/transcript",
            json={
                "transcription_id": transcription_id,
                "segments": [
                    {"segment_id": "seg-1", "speaker": "representative", "text": "Adempira"},
                ],
            },
        )
        rerun = client_with_aip.post(f"/calls/{call_id}/evaluation/rerun")
        run_pending_jobs_once(session=db_session)
        draft = client_with_aip.get(f"/calls/{call_id}/evaluation/draft").json()

    assert saved.status_code == 200
    assert rerun.status_code == 200
    assert len(aip.requests) == 2
    rerun_payload = json.loads(aip.requests[1].content)
    assert rerun_payload["transcript"]["segments"][0]["text"] == "Adem Pira"
    assert draft["transcript"]["segments"][0]["text"] == "Adempira"
    assert draft["transcript_corrections"][0]["text"] == "Adempira"
    record = db_session.get(CallUpload, uuid.UUID(call_id))
    assert record is not None
    assert record.transcript_text_edits == {"seg-1": "Adempira"}


def test_rerun_keeps_a_human_transcript_edit(
    client_with_aip: TestClient, db_session: Session, stt: FakeStt, aip: FakeAip
) -> None:
    from app.models.enums import UserRole

    aip.body = {
        **DRAFT_BODY,
        "transcript_corrections": [
            {"segment_id": "seg-1", "original": "Adem Pira", "text": "Adempira"},
        ],
    }
    actor = seed_users(db_session)[UserRole.HR]
    transcription_id = str(uuid.uuid4())
    with acting_as(actor):
        call_id = client_with_aip.post(
            "/calls",
            files={"audio": ("call.mp3", MP3_BYTES, "audio/mpeg")},
            data={"representative_id": str(actor.test_representative_id), "product_id": "IST-NYE"},
        ).json()["call_id"]
        _complete_stt(stt, call_id)
        stt.calls[call_id]["transcription_id"] = transcription_id
        stt.calls[call_id]["segments"][0]["text"] = "Adem Pira"
        client_with_aip.get(f"/calls/{call_id}")
        run_pending_jobs_once(session=db_session)
        saved = client_with_aip.patch(
            f"/calls/{call_id}/transcript",
            json={
                "transcription_id": transcription_id,
                "segments": [
                    {
                        "segment_id": "seg-1",
                        "speaker": "representative",
                        "text": "Adem Pira, merhaba.",
                    },
                ],
            },
        )
        rerun = client_with_aip.post(f"/calls/{call_id}/evaluation/rerun")
        run_pending_jobs_once(session=db_session)
        draft = client_with_aip.get(f"/calls/{call_id}/evaluation/draft").json()

    assert saved.status_code == 200
    assert rerun.status_code == 200
    rerun_payload = json.loads(aip.requests[1].content)
    assert rerun_payload["transcript"]["segments"][0]["text"] == "Adem Pira, merhaba."
    assert draft["transcript"]["segments"][0]["text"] == "Adem Pira, merhaba."
    record = db_session.get(CallUpload, uuid.UUID(call_id))
    assert record is not None
    assert record.transcript_text_edits == {"seg-1": "Adem Pira, merhaba."}


def test_evaluation_stub_endpoint_removed(
    client_with_aip: TestClient, db_session: Session, stt: FakeStt
) -> None:
    from app.models.enums import UserRole

    actor = seed_users(db_session)[UserRole.HR]
    with acting_as(actor):
        call_id = client_with_aip.post(
            "/calls",
            files={"audio": ("call.mp3", MP3_BYTES, "audio/mpeg")},
            data={"representative_id": str(actor.test_representative_id), "product_id": "IST-NYE"},
        ).json()["call_id"]
        _complete_stt(stt, call_id)
        response = client_with_aip.post(f"/calls/{call_id}/evaluation", json={})
    assert response.status_code == 404