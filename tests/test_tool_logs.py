import uuid

from app.models import CallUpload, EvaluationToolLog
from app.services.tool_log import replace_tool_logs, tool_logs_for
from app.models import UserRole
from tests.test_calls import acting_as, seed_users, stt, upload
from tests.test_scorecard_edits import _ready_call


def test_draft_and_tools_endpoint_return_stored_tool_calls(client, db_session, stt):
    actor, call_id, _ = _ready_call(client, stt, db_session)
    record = db_session.get(CallUpload, uuid.UUID(call_id))
    replace_tool_logs(
        db_session,
        record,
        [
            {
                "audit_id": "eval-1-1",
                "evaluation_id": "eval-1",
                "caller": "precheck:backfill",
                "tool": "get_product",
                "args": {"product_id": "IST-NYE"},
                "ok": True,
                "data": {"product_id": "IST-NYE", "name": "İstanbul yılbaşı"},
                "duration_ms": 12.5,
            }
        ],
    )
    db_session.commit()

    with acting_as(actor):
        draft = client.get(f"/calls/{call_id}/evaluation/draft").json()
        tools = client.get(f"/calls/{call_id}/evaluation/tools").json()

    assert draft["tool_calls"][0]["tool"] == "get_product"
    assert draft["tool_calls"][0]["args"]["product_id"] == "IST-NYE"
    assert tools["tool_calls"] == draft["tool_calls"]
    assert db_session.query(EvaluationToolLog).filter_by(call_id=record.call_id).count() == 1


def test_a_new_evaluation_replaces_the_previous_tool_log(db_session, client, stt):
    actor = seed_users(db_session)[UserRole.HR]
    with acting_as(actor):
        call_id = upload(client).json()["call_id"]
    record = db_session.get(CallUpload, uuid.UUID(call_id))
    replace_tool_logs(db_session, record, [{"tool": "get_hotel", "ok": True, "args": {}, "duration_ms": 1}])
    replace_tool_logs(
        db_session,
        record,
        [{"tool": "get_availability", "ok": False, "args": {"product_id": "KAZ-SUP"}, "error": "yok", "duration_ms": 3}],
    )
    db_session.commit()

    stored = tool_logs_for(db_session, record.call_id)
    assert [row["tool"] for row in stored] == ["get_availability"]
    assert stored[0]["ok"] is False
    assert stored[0]["error"] == "yok"
