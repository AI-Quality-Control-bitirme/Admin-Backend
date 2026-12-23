"""Every evaluation of a call is kept as a version, and an older one can be made current again."""

import uuid

import pytest
from sqlalchemy import select

from app.models import CallUpload, User
from app.models.call_upload import EvaluationVersion
from app.models.enums import UserRole
from app.services.evaluation_queue import (
    JOB_PROCESSING,
    enqueue_ready_transcripts,
    recover_interrupted_jobs,
    run_pending_jobs_once,
)
from tests.test_calls import acting_as, seed_users, stt  # noqa: F401
from tests.test_evaluation_queue import (  # noqa: F401
    DRAFT_BODY,
    _complete_stt,
    _job,
    _record,
    _upload,
    aip,
    analyst,
    client_with_aip,
)


def _tool(name: str) -> dict:
    return {"audit_id": name, "caller": "precheck", "tool": name, "args": {}, "ok": True, "duration_ms": 1}


class Desk:
    """The scorecard screen of one evaluated call."""

    def __init__(self, client, session, stt, aip, actor) -> None:
        self.client, self.session, self.aip = client, session, aip
        aip.body = {**DRAFT_BODY, "overall_score": 77.0, "tool_calls": [_tool("get_product")]}
        self.id = _upload(client, actor)
        _complete_stt(stt, self.id)
        self.transcription_id = stt.calls[self.id]["transcription_id"] = str(uuid.uuid4())
        enqueue_ready_transcripts(session=session)
        run_pending_jobs_once(session=session)

    def rerun(self, score: float, **body) -> None:
        self.aip.body = {**DRAFT_BODY, "overall_score": score, "tool_calls": [_tool("get_hotel")], **body}
        assert self.client.post(f"/calls/{self.id}/evaluation/rerun").status_code == 200
        run_pending_jobs_once(session=self.session)

    def edit(self, text: str, speaker: str = "representative") -> None:
        assert self.client.patch(
            f"/calls/{self.id}/transcript",
            json={
                "transcription_id": self.transcription_id,
                "segments": [{"segment_id": "seg-1", "speaker": speaker, "text": text}],
            },
        ).status_code == 200

    def score(self, score: int) -> None:
        assert self.client.put(
            f"/calls/{self.id}/evaluation/draft",
            json={"agents": [{"agent": "communication", "criteria": [
                {"criterion_id": "COM1", "score": score, "reason": "elle"}]}]},
        ).status_code == 200

    def versions(self) -> list[dict]:
        response = self.client.get(f"/calls/{self.id}/evaluation/versions")
        assert response.status_code == 200, response.text
        return response.json()

    def version(self, number: int) -> dict:
        response = self.client.get(f"/calls/{self.id}/evaluation/versions/{number}")
        assert response.status_code == 200, response.text
        return response.json()

    def use(self, number: int):
        return self.client.post(f"/calls/{self.id}/evaluation/versions/{number}/use")

    def draft(self) -> dict:
        return self.client.get(f"/calls/{self.id}/evaluation/draft").json()

    def text(self) -> str:
        return self.client.get(f"/calls/{self.id}/transcript").json()["segments"][0]["text"]


@pytest.fixture
def desk(client_with_aip, db_session, stt, aip, analyst) -> Desk:  # noqa: F811
    return Desk(client_with_aip, db_session, stt, aip, analyst)


def test_every_evaluation_is_kept_and_the_newest_is_current(desk) -> None:
    desk.rerun(66.0)

    listed = [(row["number"], row["score"], row["current"], row["edited"]) for row in desk.versions()]
    assert listed == [(2, 66.0, True, False), (1, 77.0, False, False)]
    assert all(row["created_at"] and not row["published"] for row in desk.versions())
    assert (desk.draft()["overall_score"], desk.draft()["version_number"]) == (66.0, 2)


def test_an_old_version_shows_its_own_scores_transcript_and_tool_calls(desk) -> None:
    desk.edit("Birinci metin")
    desk.rerun(66.0)
    desk.edit("İkinci metin")

    old = desk.version(1)

    assert (old["overall_score"], old["version_number"]) == (77.0, 1)
    assert old["transcript"]["segments"][0]["text"] == "Birinci metin"
    assert old["transcript"]["segments"][0]["original_text"] == "Merhaba"
    assert [call["tool"] for call in old["tool_calls"]] == ["get_product"]
    assert desk.draft()["overall_score"] == 66.0  # looking at it changes nothing


def test_going_back_brings_the_scores_transcript_and_tool_calls_back(desk) -> None:
    desk.edit("Birinci metin", speaker="customer")
    desk.rerun(66.0)
    desk.edit("İkinci metin")

    response = desk.use(1)

    assert response.status_code == 200
    assert (response.json()["overall_score"], response.json()["version_number"]) == (77.0, 1)
    assert [(row["number"], row["current"]) for row in desk.versions()] == [(2, False), (1, True)]
    assert desk.text() == "Birinci metin"
    assert [call["tool"] for call in desk.draft()["tool_calls"]] == ["get_product"]
    assert desk.version(2)["transcript"]["segments"][0]["text"] == "İkinci metin"

    assert desk.use(2).status_code == 200
    assert (desk.text(), desk.draft()["overall_score"]) == ("İkinci metin", 66.0)


def test_edits_stay_in_the_version_they_were_made_in(desk, db_session) -> None:
    desk.score(1)
    desk.rerun(66.0)

    assert [(row["number"], row["score"], row["edited"]) for row in desk.versions()] == [
        (2, 66.0, False), (1, 20.0, True),
    ]
    first = db_session.scalar(select(EvaluationVersion).where(EvaluationVersion.number == 1))
    assert first.ai_result["overall_score"] == 77.0  # what the AI said is never edited
    assert first.ai_result["agents"] == DRAFT_BODY["agents"]


def test_a_new_evaluation_after_going_back_gets_the_next_number(desk) -> None:
    desk.rerun(66.0)
    desk.use(1)
    desk.rerun(71.0)
    assert [(row["number"], row["score"], row["current"]) for row in desk.versions()] == [
        (3, 71.0, True), (2, 66.0, False), (1, 77.0, False),
    ]


@pytest.mark.parametrize("interrupted", [False, True])
def test_a_failed_reevaluation_leaves_the_old_result(desk, db_session, aip, interrupted) -> None:  # noqa: F811
    desk.rerun(66.0, transcript_corrections=[{"segment_id": "seg-1", "original": "Merhaba", "text": "Merhabalar"}])
    assert desk.text() == "Merhabalar"

    aip.down = True
    assert desk.client.post(f"/calls/{desk.id}/evaluation/rerun").status_code == 200
    if interrupted:
        job = _job(db_session, desk.id)
        job.status, job.attempt_count = JOB_PROCESSING, 3
        db_session.commit()
        recover_interrupted_jobs(session=db_session)
    else:
        run_pending_jobs_once(session=db_session)
    db_session.expire_all()

    status = desk.client.get(f"/calls/{desk.id}").json()
    assert (status["stage"], bool(status["error_message"])) == ("evaluation_complete", True)
    assert (desk.draft()["overall_score"], desk.text()) == (66.0, "Merhabalar")
    assert len(desk.versions()) == 2

    aip.down = False
    desk.rerun(71.0)
    assert desk.client.get(f"/calls/{desk.id}").json()["error_message"] is None
    assert desk.draft()["overall_score"] == 71.0


def test_the_version_cannot_change_while_an_evaluation_runs(desk) -> None:
    desk.rerun(66.0)
    desk.client.post(f"/calls/{desk.id}/evaluation/rerun")
    assert desk.use(1).status_code == 409
    assert desk.version(1)["overall_score"] == 77.0  # reading an old one still works
    assert desk.client.get(f"/calls/{desk.id}/evaluation/draft").status_code == 409


def test_an_unknown_version_is_not_found(desk) -> None:
    assert desk.client.get(f"/calls/{desk.id}/evaluation/versions/9").status_code == 404
    assert desk.use(9).status_code == 404


def test_the_published_card_remembers_its_version(desk, db_session, analyst) -> None:  # noqa: F811
    admin = db_session.scalar(
        select(User).where(User.company_id == analyst.company_id, User.role == UserRole.COMPANY_ADMIN)
    )
    assert desk.draft()["published_version"] is None
    with acting_as(admin):
        published = desk.client.post(
            f"/calls/{desk.id}/evaluation/publish", params={"version": desk.draft()["version"]}
        )
        assert published.status_code == 201
        desk.rerun(66.0)
        assert [(row["number"], row["published"]) for row in desk.versions()] == [(2, False), (1, True)]
        assert (desk.draft()["version_number"], desk.draft()["published_version"]) == (2, 1)


def test_only_managers_of_the_same_company_reach_the_versions(desk, db_session, analyst) -> None:  # noqa: F811
    paths = [("GET", ""), ("GET", "/1"), ("POST", "/1/use")]
    operator = db_session.scalar(
        select(User).where(User.company_id == analyst.company_id, User.role == UserRole.OPERATOR)
    )
    outsider = seed_users(db_session, "Baska Otel")[UserRole.HR]
    for user, expected in [(operator, 403), (outsider, 404)]:
        with acting_as(user):
            for method, path in paths:
                response = desk.client.request(method, f"/calls/{desk.id}/evaluation/versions{path}")
                assert response.status_code == expected, (user.role, method, path)


def test_a_result_from_before_versions_becomes_the_first_one(desk, db_session) -> None:
    """A draft without a version row must not be lost by the next evaluation."""
    db_session.query(EvaluationVersion).delete()
    _record(db_session, desk.id).current_version = None
    db_session.commit()
    desk.rerun(66.0)
    assert [(row["number"], row["score"]) for row in desk.versions()] == [(2, 66.0), (1, 77.0)]
    assert db_session.get(CallUpload, uuid.UUID(desk.id)).current_version == 2


def test_a_stale_screen_cannot_write_into_another_version(desk) -> None:
    desk.rerun(66.0)
    assert desk.use(1).status_code == 200  # in another tab; this one still shows version 2
    scores = {"agents": [{"agent": "communication", "criteria": [
        {"criterion_id": "COM1", "score": 0, "reason": "V2 için"}]}]}
    transcript = {"transcription_id": desk.transcription_id, "segments": [
        {"segment_id": "seg-1", "speaker": "customer", "text": "V2 metni"}]}

    def save(number: int) -> list[int]:
        return [
            desk.client.patch(f"/calls/{desk.id}/transcript", json={**transcript, "version_number": number}).status_code,
            desk.client.put(f"/calls/{desk.id}/evaluation/draft", json={**scores, "version_number": number}).status_code,
        ]

    assert save(2) == [409, 409]
    assert (desk.draft()["overall_score"], desk.text()) == (77.0, "Merhaba")
    assert save(1) == [200, 200]


def test_a_speaker_corrected_on_the_call_page_reaches_the_scorecard_and_its_version(desk) -> None:
    before = desk.draft()["transcript"]["segments"][0]["speaker"]
    other = "customer" if before == "representative" else "representative"
    assert desk.client.patch(
        f"/calls/{desk.id}/transcript/speakers",
        json={"transcription_id": desk.transcription_id, "corrections": {"seg-1": other}},
    ).status_code == 200

    assert desk.draft()["transcript"]["segments"][0]["speaker"] == other
    assert desk.version(1)["transcript"]["segments"][0]["speaker"] == other
