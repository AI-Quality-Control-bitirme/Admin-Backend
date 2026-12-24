import uuid

from tests.test_calls import acting_as, seed_users, stt, upload
from app.models import UserRole


def test_analyst_correction_persists_without_changing_stt(
    client, db_session, stt,
):
    team = seed_users(db_session)
    other_team = seed_users(db_session, "Başka Şirket")
    raw = {"segment_id": "segment-1", "start_ms": 0, "end_ms": 800, "text": "Merhaba", "speaker": "customer"}
    transcription_id = str(uuid.uuid4())
    with acting_as(team[UserRole.HR]):
        call_id = upload(client).json()["call_id"]
        stt.set_status(call_id, "completed")
        stt.calls[call_id].update(transcription_id=transcription_id, segments=[raw])
        path = f"/calls/{call_id}/transcript"
        corrections = {"transcription_id": transcription_id, "corrections": {"segment-1": "representative"}}
        assert client.patch(f"{path}/speakers", json={
            **corrections, "corrections": {"segment-1": "unknown"},
        }).status_code == 422
        assert client.patch(f"{path}/speakers", json={
            **corrections, "corrections": {"missing-id": "representative"},
        }).status_code == 422
        assert client.patch(f"{path}/speakers", json=corrections).status_code == 200
        segment = client.get(path).json()["segments"][0]
        assert segment["speaker"] == "representative"
        assert segment["segment_id"] == raw["segment_id"]
        assert raw["speaker"] == "customer"

    with acting_as(team[UserRole.COMPANY_ADMIN]):
        corrected = client.patch(f"{path}/speakers", json={
            **corrections, "corrections": {"segment-1": "customer"},
        })
        assert corrected.status_code == 200
        assert corrected.json()["segments"][0]["speaker"] == "customer"
    for role in (UserRole.OPERATOR, UserRole.SUPER_ADMIN):
        with acting_as(team[role]):
            assert client.patch(f"{path}/speakers", json=corrections).status_code == 403
    with acting_as(other_team[UserRole.HR]):
        assert client.patch(f"{path}/speakers", json=corrections).status_code == 404

    stt.calls[call_id]["transcription_id"] = str(uuid.uuid4())
    with acting_as(team[UserRole.HR]):
        assert client.patch(f"{path}/speakers", json=corrections).status_code == 409
        assert client.get(path).json()["segments"][0]["speaker"] == "customer"
