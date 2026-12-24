import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import CallUpload
from tests.test_company_users import acting_as, seed_company, seed_super_admin


def _call(db: Session, company_id, filename: str, draft: dict | None = None) -> CallUpload:
    record = CallUpload(
        call_id=uuid.uuid4(),
        correlation_id=uuid.uuid4(),
        company_id=company_id,
        original_filename=filename,
        product_id="KAZ-SUP",
        evaluation_phase="complete" if draft else "none",
        evaluation_draft=draft,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def test_super_admin_lists_every_company_upload(client: TestClient, db_session: Session) -> None:
    first, _ = seed_company(db_session, name="Mock OTA", admin_email="admin@mock.example")
    second, _ = seed_company(db_session, name="Ege Tur", admin_email="admin@ege.example")
    root = seed_super_admin(db_session)
    _call(db_session, first.id, "kaz.wav", {"overall_score": 82, "call_type": "enquiry", "agent_traces": []})
    _call(db_session, second.id, "ege.wav")

    with acting_as(root):
        response = client.get("/super-admin/evaluations")

    assert response.status_code == 200
    names = {row["company_name"] for row in response.json()}
    files = {row["original_filename"] for row in response.json()}
    assert names == {"Mock OTA", "Ege Tur"}
    assert files == {"kaz.wav", "ege.wav"}


def test_super_admin_sees_agent_prompt_tools_and_response(client: TestClient, db_session: Session) -> None:
    company, admin = seed_company(db_session, name="Mock OTA", admin_email="admin@mock.example")
    root = seed_super_admin(db_session)
    record = _call(
        db_session,
        company.id,
        "kaz.wav",
        {
            "overall_score": 82,
            "call_type": "enquiry",
            "agents": [{"agent": "product_knowledge", "criteria": []}],
            "agent_traces": [{
                "agent": "precheck",
                "system_prompt": "You are precheck.",
                "user_prompt": "S1 temsilci: fiyat 36000",
                "response": "{\"call_type\":\"enquiry\"}",
                "tool_calls": [{
                    "tool": "get_product",
                    "args": {"product_id": "KAZ-SUP"},
                    "ok": True,
                    "data": {"payment": {"card_total": 35000}},
                }],
            }],
        },
    )

    with acting_as(root):
        detail = client.get(f"/super-admin/evaluations/{record.call_id}")
    with acting_as(admin):
        denied = client.get("/super-admin/evaluations")

    assert detail.status_code == 200
    body = detail.json()
    assert body["trace_recorded"] is True
    assert body["agent_traces"][0]["system_prompt"] == "You are precheck."
    assert body["agent_traces"][0]["tool_calls"][0]["data"]["payment"]["card_total"] == 35000
    assert denied.status_code == 403

    with acting_as(admin):
        company_draft = client.get(f"/calls/{record.call_id}/evaluation/draft")
    assert company_draft.status_code == 200
    assert "agent_traces" not in company_draft.json()
