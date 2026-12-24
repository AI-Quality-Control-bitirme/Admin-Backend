import json
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.main import app
from app.models import CallUpload, EvaluationJob
from app.models.enums import UserRole
from app.services.evaluation_queue import (
    JOB_COMPLETED,
    JOB_FAILED,
    JOB_PENDING,
    JOB_PROCESSING,
    JOB_WAITING,
    RETRY_DELAYS_S,
    enqueue_ready_transcripts,
    recover_interrupted_jobs,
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
        self.progress: dict | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/progress"):
            if self.progress is None:
                raise httpx.ConnectError("connection refused", request=request)
            return httpx.Response(200, json=self.progress)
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


def _upload(client: TestClient, actor, **data: str) -> str:
    response = client.post(
        "/calls",
        files={"audio": ("call.mp3", MP3_BYTES, "audio/mpeg")},
        data={"representative_id": str(actor.test_representative_id), "product_id": "IST-NYE", **data},
    )
    assert response.status_code == 201, response.text
    return response.json()["call_id"]


def _job(session: Session, call_id: str) -> EvaluationJob | None:
    session.expire_all()
    return session.get(EvaluationJob, uuid.UUID(call_id))


def _record(session: Session, call_id: str) -> CallUpload:
    record = session.get(CallUpload, uuid.UUID(call_id))
    assert record is not None
    return record


@pytest.fixture
def analyst(db_session: Session):
    user = seed_users(db_session)[UserRole.HR]
    with acting_as(user):
        yield user


def test_evaluation_starts_without_anyone_opening_the_call(client_with_aip, db_session, stt, aip, analyst) -> None:
    call_id = _upload(client_with_aip, analyst)
    assert _job(db_session, call_id).status == JOB_WAITING
    assert enqueue_ready_transcripts(session=db_session) == 0
    assert run_pending_jobs_once(session=db_session) == 0

    _complete_stt(stt, call_id)
    assert enqueue_ready_transcripts(session=db_session) == 1
    assert _record(db_session, call_id).evaluation_phase == "evaluating"
    assert enqueue_ready_transcripts(session=db_session) == 0
    assert run_pending_jobs_once(session=db_session) == 1

    assert _job(db_session, call_id).status == JOB_COMPLETED
    assert len(aip.requests) == 1


def test_a_call_from_before_the_queue_is_not_evaluated_on_its_own(client_with_aip, db_session, stt, aip, analyst) -> None:
    call_id = _upload(client_with_aip, analyst)
    db_session.delete(_job(db_session, call_id))
    db_session.commit()
    _complete_stt(stt, call_id)

    assert enqueue_ready_transcripts(session=db_session) == 0
    assert run_pending_jobs_once(session=db_session) == 0
    assert _record(db_session, call_id).evaluation_phase == "none"


def test_a_failed_transcription_leaves_the_queue(client_with_aip, db_session, stt, aip, analyst) -> None:
    call_id = _upload(client_with_aip, analyst)
    stt.set_status(call_id, "failed", "no speech")

    assert enqueue_ready_transcripts(session=db_session) == 0
    assert _job(db_session, call_id) is None
    assert client_with_aip.get(f"/calls/{call_id}").json()["error_message"] == "no speech"


def test_one_unreadable_call_does_not_hold_up_the_others(client_with_aip, db_session, stt, aip, analyst) -> None:
    broken, good = _upload(client_with_aip, analyst), _upload(client_with_aip, analyst)
    stt.set_status(broken, "unheard-of")
    _complete_stt(stt, good)

    assert enqueue_ready_transcripts(session=db_session) == 1
    assert _job(db_session, broken).status == JOB_WAITING
    assert _job(db_session, good).status == JOB_PENDING

    stt.down = True
    assert enqueue_ready_transcripts(session=db_session) == 0
    assert _job(db_session, broken).status == JOB_WAITING


def test_a_job_cut_off_by_a_restart_runs_again(client_with_aip, db_session, stt, aip, analyst) -> None:
    call_id = _upload(client_with_aip, analyst)
    _complete_stt(stt, call_id)
    enqueue_ready_transcripts(session=db_session)
    job = _job(db_session, call_id)
    job.status, job.attempt_count = JOB_PROCESSING, 1
    db_session.commit()

    assert run_pending_jobs_once(session=db_session) == 0
    assert recover_interrupted_jobs(session=db_session) == 1
    assert run_pending_jobs_once(session=db_session) == 1

    job = _job(db_session, call_id)
    assert (job.status, job.attempt_count) == (JOB_COMPLETED, 2)
    assert recover_interrupted_jobs(session=db_session) == 0


def test_a_job_cut_off_on_its_last_attempt_fails_and_can_be_rerun(client_with_aip, db_session, stt, aip, analyst) -> None:
    call_id = _upload(client_with_aip, analyst)
    _complete_stt(stt, call_id)
    enqueue_ready_transcripts(session=db_session)
    job = _job(db_session, call_id)
    job.status, job.attempt_count = JOB_PROCESSING, 3
    db_session.commit()

    recover_interrupted_jobs(session=db_session)

    assert _job(db_session, call_id).status == JOB_FAILED
    status = client_with_aip.get(f"/calls/{call_id}").json()
    assert (status["stage"], bool(status["error_message"])) == ("failed", True)
    assert client_with_aip.post(f"/calls/{call_id}/evaluation/rerun").status_code == 200
    assert run_pending_jobs_once(session=db_session) == 1


def test_the_worker_waits_before_it_tries_again(client_with_aip, db_session, stt, aip, analyst) -> None:
    aip.failures_remaining = 2
    call_id = _upload(client_with_aip, analyst)
    _complete_stt(stt, call_id)
    enqueue_ready_transcripts(session=db_session)

    def attempts_after(seconds: float) -> int:
        job = _job(db_session, call_id)
        job.updated_at = datetime.now(timezone.utc) - timedelta(seconds=seconds)
        db_session.commit()
        run_pending_jobs_once(session=db_session, retry_delays_s=RETRY_DELAYS_S)
        return _job(db_session, call_id).attempt_count

    first, second = RETRY_DELAYS_S
    assert attempts_after(0) == 1  # a new job does not wait
    assert attempts_after(first - 5) == 1
    assert attempts_after(first + 5) == 2
    assert attempts_after(second - 5) == 2
    assert attempts_after(second + 5) == 3
    assert _job(db_session, call_id).status == JOB_COMPLETED


@pytest.mark.parametrize(
    ("job_status", "progress", "waiting"),
    [
        (JOB_PROCESSING, {"waiting_for_llm_limit": True, "retry_in_s": 40}, True),
        (JOB_PROCESSING, {"waiting_for_llm_limit": False, "retry_in_s": None}, False),
        (JOB_PROCESSING, ["unexpected"], False),
        (JOB_PROCESSING, None, False),  # AIP cannot be reached
        (JOB_PENDING, {"waiting_for_llm_limit": True, "retry_in_s": 40}, False),
    ],
)
def test_the_status_says_when_the_ai_waits_for_its_limit(
    client_with_aip, db_session, stt, aip, analyst, job_status, progress, waiting
) -> None:
    call_id = _upload(client_with_aip, analyst)
    _complete_stt(stt, call_id)
    enqueue_ready_transcripts(session=db_session)
    _job(db_session, call_id).status = job_status
    db_session.commit()
    aip.progress = progress

    status = client_with_aip.get(f"/calls/{call_id}").json()

    assert status["stage"] == "evaluating"
    assert status["waiting_for_llm_limit"] is waiting


def test_the_call_date_reaches_the_ai_but_not_the_stt_service(client_with_aip, db_session, stt, aip, analyst) -> None:
    call_id = _upload(client_with_aip, analyst, call_date="2026-12-01")
    assert b"2026-12-01" not in stt.requests[-1].content
    _complete_stt(stt, call_id)
    assert client_with_aip.get(f"/calls/{call_id}").json()["call_date"] == "2026-12-01"
    run_pending_jobs_once(session=db_session)

    assert json.loads(aip.requests[0].content)["call_date"] == "2026-12-01"


def test_a_call_without_a_date_sends_none(client_with_aip, db_session, stt, aip, analyst) -> None:
    call_id = _upload(client_with_aip, analyst, call_date="")
    _complete_stt(stt, call_id)
    assert client_with_aip.get(f"/calls/{call_id}").json()["call_date"] is None
    run_pending_jobs_once(session=db_session)

    assert json.loads(aip.requests[0].content)["call_date"] is None


@pytest.mark.parametrize("call_date", ["01.12.2026", "2026-13-01", "2999-01-01"])
def test_an_impossible_call_date_is_refused(client_with_aip, stt, aip, analyst, call_date) -> None:
    before = len(stt.requests)
    response = client_with_aip.post(
        "/calls",
        files={"audio": ("call.mp3", MP3_BYTES, "audio/mpeg")},
        data={"representative_id": str(analyst.test_representative_id), "product_id": "IST-NYE", "call_date": call_date},
    )
    assert response.status_code == 422
    assert len(stt.requests) == before


def test_a_broken_transcript_check_does_not_stop_the_evaluations(monkeypatch) -> None:
    from app.services import evaluation_queue

    class OneRound:
        rounds = 0

        def is_set(self) -> bool:
            return self.rounds >= 2

        def wait(self, _: float) -> None:
            self.rounds += 1

    steps: list[str] = []

    def broken() -> None:
        raise ValueError("not JSON")

    monkeypatch.setattr(evaluation_queue, "recover_interrupted_jobs", lambda: steps.append("recover"))
    monkeypatch.setattr(evaluation_queue, "enqueue_ready_transcripts", broken)
    monkeypatch.setattr(
        evaluation_queue, "run_pending_jobs_once", lambda *, retry_delays_s: steps.append(f"run {retry_delays_s}")
    )

    evaluation_queue._worker_loop(OneRound(), 0)

    assert steps == ["recover", f"run {RETRY_DELAYS_S}", f"run {RETRY_DELAYS_S}"]
