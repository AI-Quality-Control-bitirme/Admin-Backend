import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.evaluation.catalog import READY_AGENTS
from app.models import User
from app.models.hotel import CompanyAgentBinding, CompanyHotelEndpoint
from tests.test_company_users import acting_as, seed_company, seed_super_admin, user_payload

COMMUNICATION_PROMPT = next(item.prompt for item in READY_AGENTS if item.key == "communication")


def test_catalog_is_visible_to_super_admin_and_company_admin(
    client: TestClient, db_session: Session
) -> None:
    super_admin = seed_super_admin(db_session)
    _, admin = seed_company(db_session, name="Rezona Otel", admin_email="admin@rezona.example")
    with acting_as(admin):
        created = client.post("/users", json=user_payload(email="hr@rezona.example", role="hr"))
    assert created.status_code == 201

    with acting_as(super_admin):
        super_response = client.get("/evaluation/catalog")
    with acting_as(admin):
        admin_response = client.get("/evaluation/catalog")

    assert super_response.status_code == 200
    assert admin_response.json() == super_response.json()
    body = super_response.json()
    assert [agent["key"] for agent in body["agents"]] == [
        "communication",
        "product",
        "procedure",
        "sales",
        "resolution",
    ]
    assert body["agents"][0] == {"key": "communication", "title": "İletişim"}
    assert COMMUNICATION_PROMPT not in super_response.text
    assert all("prompt" not in agent for agent in body["agents"])
    assert [tool["key"] for tool in body["tools"]] == [
        "get_product",
        "get_availability",
        "get_procedure",
    ]

    hr_user = db_session.scalar(select(User).where(User.email == "hr@rezona.example"))
    assert hr_user is not None
    with acting_as(hr_user):
        assert client.get("/evaluation/catalog").status_code == 403
    assert client.get("/evaluation/catalog").status_code == 401


def test_super_admin_sets_hotel_endpoint_without_returning_the_token(
    client: TestClient, db_session: Session
) -> None:
    super_admin = seed_super_admin(db_session)
    company, admin = seed_company(db_session, name="Rezona Otel", admin_email="admin@rezona.example")

    with acting_as(admin):
        forbidden = client.put(
            f"/companies/{company.id}/hotel",
            json={"base_url": "https://hotel.example"},
        )
    assert forbidden.status_code == 403

    with acting_as(super_admin):
        missing = client.get(f"/companies/{company.id}/hotel")
        created = client.put(
            f"/companies/{company.id}/hotel",
            json={"base_url": "https://hotel.example/", "api_token": "secret-token"},
        )
        kept = client.put(
            f"/companies/{company.id}/hotel",
            json={"base_url": "https://hotel.example"},
        )
        cleared = client.put(
            f"/companies/{company.id}/hotel",
            json={"base_url": "https://other.example", "api_token": ""},
        )
        invalid = client.put(
            f"/companies/{company.id}/hotel",
            json={"base_url": "https://hotel.example/v1"},
        )
        unknown = client.put(
            f"/companies/{uuid.uuid4()}/hotel",
            json={"base_url": "https://hotel.example"},
        )

    assert missing.status_code == 200
    assert missing.json()["base_url"] is None
    assert missing.json()["has_token"] is False
    assert created.status_code == 200
    assert created.json() == {
        "company_id": str(company.id),
        "base_url": "https://hotel.example",
        "has_token": True,
    }
    assert "secret-token" not in created.text
    assert kept.json()["has_token"] is True
    assert kept.json()["base_url"] == "https://hotel.example"
    assert cleared.json()["has_token"] is False
    assert cleared.json()["base_url"] == "https://other.example"
    assert invalid.status_code == 422
    assert unknown.status_code == 404

    stored = db_session.get(CompanyHotelEndpoint, company.id)
    assert stored is not None
    assert stored.api_token is None


def test_company_admin_selects_agents_and_tools(client: TestClient, db_session: Session) -> None:
    super_admin = seed_super_admin(db_session)
    company, admin = seed_company(db_session, name="Rezona Otel", admin_email="admin@rezona.example")
    _, other = seed_company(db_session, name="Ege Resort", admin_email="ege@ege.example")

    payload = {
        "agents": [{
            "agent": "communication",
            "rules": ["Karşılama otel adını içersin", "Kapanışta veda etsin"],
            "tools": [
                {"tool": "get_product", "endpoint": "https://hotel.example/v1/products/{id}"},
                {"tool": "get_procedure", "endpoint": "https://hotel.example/v1/procedures/{call_type}"},
            ],
        }]
    }
    with acting_as(admin):
        saved = client.put("/companies/me/evaluation", json=payload)
        loaded = client.get("/companies/me/evaluation")
        duplicate = client.put(
            "/companies/me/evaluation",
            json={"agents": [
                {"agent": "communication", "tools": [{"tool": "get_product", "endpoint": "https://hotel.example/a"}]},
                {"agent": "communication", "tools": []},
            ]},
        )
        unknown_tool = client.put(
            "/companies/me/evaluation",
            json={"agents": [{"agent": "communication", "tools": [{"tool": "book_room", "endpoint": "https://hotel.example/a"}]}]},
        )
        unknown_agent = client.put(
            "/companies/me/evaluation",
            json={"agents": [{"agent": "not_an_agent", "tools": []}]},
        )
        missing_endpoint = client.put(
            "/companies/me/evaluation",
            json={"agents": [{"agent": "communication", "tools": [{"tool": "get_product", "endpoint": "otel.example"}]}]},
        )
    with acting_as(super_admin):
        super_denied = client.get("/companies/me/evaluation")
    with acting_as(other):
        other_view = client.get("/companies/me/evaluation")

    assert saved.status_code == 200
    assert saved.json() == {
        "agents": [{
            "agent": "communication",
            "rules": ["Karşılama otel adını içersin", "Kapanışta veda etsin"],
            "tools": [
                {"tool": "get_procedure", "endpoint": "https://hotel.example/v1/procedures/{call_type}"},
                {"tool": "get_product", "endpoint": "https://hotel.example/v1/products/{id}"},
            ],
        }]
    }
    assert loaded.json() == saved.json()
    assert duplicate.status_code == 422
    assert unknown_tool.status_code == 422
    assert unknown_agent.status_code == 422
    assert missing_endpoint.status_code == 422
    assert super_denied.status_code == 403
    assert other_view.json() == {"agents": []}
    assert company.id != other.company_id

    with acting_as(other):
        other_saved = client.put(
            "/companies/me/evaluation",
            json={"agents": [{"agent": "communication", "prompt": "Ege oteli kısa karşılama ister.", "tools": []}]},
        )
    with acting_as(admin):
        admin_again = client.get("/companies/me/evaluation")

    assert other_saved.status_code == 200
    assert "prompt" not in other_saved.text
    assert "Ege oteli" not in other_saved.text
    assert admin_again.json()["agents"][0]["rules"] == [
        "Karşılama otel adını içersin",
        "Kapanışta veda etsin",
    ]
    db_session.expire_all()
    stored = {
        row.company_id: row.prompt
        for row in db_session.scalars(select(CompanyAgentBinding))
    }
    assert stored[company.id] == COMMUNICATION_PROMPT
    assert stored[other.company_id] == COMMUNICATION_PROMPT


def test_unauthenticated_evaluation_requests_are_rejected(client: TestClient) -> None:
    assert client.get("/companies/me/evaluation").status_code == 401
    assert client.put("/companies/me/evaluation", json={"agents": []}).status_code == 401
    assert client.put(
        "/companies/00000000-0000-0000-0000-000000000001/hotel",
        json={"base_url": "https://hotel.example"},
    ).status_code == 401
