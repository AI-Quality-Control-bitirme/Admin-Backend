import uuid

import pytest
from sqlalchemy import select

from app.models import CallUpload, User, UserRole
from app.services.call_service import _overall_from_agents
from tests.test_calls import acting_as, seed_users, stt, upload


def _ready_call(client, stt, db_session, role=UserRole.HR):
    actor = seed_users(db_session)[role]
    transcription_id = str(uuid.uuid4())
    raw = {
        "segment_id": "segment-1",
        "start_ms": 0,
        "end_ms": 800,
        "text": "Merhaba",
        "speaker": "customer",
    }
    with acting_as(actor):
        call_id = upload(client).json()["call_id"]
        stt.set_status(call_id, "completed")
        stt.calls[call_id].update(transcription_id=transcription_id, segments=[raw])
    record = db_session.get(CallUpload, uuid.UUID(call_id))
    record.evaluation_phase = "complete"
    record.evaluation_draft = {
        "call_id": call_id,
        "call_type": "enquiry",
        "overall_score": 0,
        "review_required": False,
        "agents": [
            {
                "agent": "communication",
                "criteria": [
                    {
                        "criterion_id": "COM1",
                        "criterion_name": "Greeting",
                        "score": 0,
                        "reason": "Eksik karşılama",
                        "evidence_segment_ids": ["segment-1"],
                    }
                ],
            }
        ],
        "transcript": {
            "transcription_id": transcription_id,
            "transcript_text": "Merhaba",
            "language": "tr",
            "created_at": "2026-12-20T12:00:00+00:00",
            "segments": [raw],
        },
    }
    db_session.commit()
    return actor, call_id, transcription_id


@pytest.mark.parametrize("role", [UserRole.COMPANY_ADMIN, UserRole.HR])
def test_managers_can_edit_transcript_and_scores(client, db_session, stt, role):
    actor, call_id, transcription_id = _ready_call(client, stt, db_session, role)
    with acting_as(actor):
        edited = client.patch(
            f"/calls/{call_id}/transcript",
            json={
                "transcription_id": transcription_id,
                "segments": [
                    {
                        "segment_id": "segment-1",
                        "speaker": "representative",
                        "text": "Merhaba, Rezona Otel.",
                    }
                ],
            },
        )
        saved = client.put(
            f"/calls/{call_id}/evaluation/draft",
            json={
                "agents": [
                    {
                        "agent": "communication",
                        "criteria": [
                            {
                                "criterion_id": "COM1",
                                "score": 5,
                                "reason": "Karşılama düzeltildi.",
                            }
                        ],
                    }
                ]
            },
        )
        transcript = client.get(f"/calls/{call_id}/transcript").json()
        draft = client.get(f"/calls/{call_id}/evaluation/draft").json()

    assert edited.status_code == 200
    assert transcript["segments"][0]["speaker"] == "representative"
    assert transcript["segments"][0]["text"] == "Merhaba, Rezona Otel."
    assert saved.status_code == 200
    assert draft["overall_score"] == 100
    assert draft["agents"][0]["criteria"][0]["score"] == 5
    assert draft["manually_edited"] is True
    assert draft["transcript"]["segments"][0]["text"] == "Merhaba, Rezona Otel."
    assert draft["transcript"]["segments"][0]["original_text"] == "Merhaba"


def test_operator_cannot_edit_scorecard(client, db_session, stt):
    actor, call_id, transcription_id = _ready_call(client, stt, db_session)
    operator = db_session.scalar(
        select(User).where(User.company_id == actor.company_id, User.role == UserRole.OPERATOR)
    )
    assert operator is not None
    with acting_as(operator):
        assert client.patch(
            f"/calls/{call_id}/transcript",
            json={
                "transcription_id": transcription_id,
                "segments": [
                    {"segment_id": "segment-1", "speaker": "representative", "text": "Merhaba"}
                ],
            },
        ).status_code == 403
        assert client.put(
            f"/calls/{call_id}/evaluation/draft",
            json={"agents": [{"agent": "communication", "criteria": [
                {"criterion_id": "COM1", "score": 4, "reason": "ok"}
            ]}]},
        ).status_code == 403


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([{"score": 5, "weight": 3.0}, {"score": 0, "weight": 1.0}], 75.0),
        ([{"score": 5, "weight": 3.0}, {"score": None, "weight": 1.0}], 100.0),
        ([{"score": 5}, {"score": 0}], 50.0),  # drafts stored before weights existed
        ([{"score": None, "weight": 1.0}], None),
    ],
)
def test_overall_score_uses_criterion_weights(rows: list[dict], expected: float | None) -> None:
    assert _overall_from_agents([{"criteria": rows}]) == expected
