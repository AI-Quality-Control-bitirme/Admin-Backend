import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.evaluation.catalog import CALL_TYPES, READY_AGENTS
from app.models import User
from app.models.company_settings import CompanyAgentBinding
from tests.evaluation_helpers import put_company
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
        "product_knowledge",
        "procedure",
        "sales",
        "problem_resolution",
    ]
    assert body["agents"][0] == {"key": "communication", "title": "İletişim", "is_ready": True}
    assert COMMUNICATION_PROMPT not in super_response.text
    assert all("prompt" not in agent for agent in body["agents"])
    assert [tool["key"] for tool in body["tools"]] == [
        "get_product",
        "get_availability",
        "get_hotel",
        "get_procedure",
    ]

    hr_user = db_session.scalar(select(User).where(User.email == "hr@rezona.example"))
    assert hr_user is not None
    with acting_as(hr_user):
        assert client.get("/evaluation/catalog").status_code == 403
    assert client.get("/evaluation/catalog").status_code == 401


def test_there_is_no_separate_agency_address(client: TestClient, db_session: Session) -> None:
    """The address of each tool is part of the company's own tool settings."""
    super_admin = seed_super_admin(db_session)
    company, _ = seed_company(db_session, name="Rezona Otel", admin_email="admin@rezona.example")
    with acting_as(super_admin):
        assert client.get(f"/companies/{company.id}/ota").status_code == 404


@pytest.mark.parametrize(
    ("endpoint", "status"),
    [
        ("https://ota.example/v1/products/{product_id}", 200),
        ("https://ota.example/v1/products/{id}", 200),
        ("https://ota.example/v1/products", 422),
        ("https://ota.example/v1/{a}/products/{b}", 422),
        ("https://ota.example/v1/products/p-{id}", 422),
        ("https://{id}.example/v1/products", 422),
        ("https://ota.example/v1/products/{id}?key=1", 422),
        ("https://user:pw@ota.example/v1/products/{id}", 422),
        ("https://ota.example:99999/v1/products/{id}", 422),
        ("ftp://ota.example/v1/products/{id}", 422),
        ("https://ota.example/" + "a" * 500 + "/{id}", 422),
    ],
)
def test_a_tool_address_names_the_place_of_the_value(
    client: TestClient, db_session: Session, endpoint: str, status: int
) -> None:
    _, admin = seed_company(db_session, name="Rezona Otel", admin_email="admin@rezona.example")
    response = put_company(
        client, admin, {"agent": "communication", "tools": [{"tool": "get_product", "endpoint": endpoint}]}
    )
    assert response.status_code == status


def test_a_tool_has_one_address_in_the_company(client: TestClient, db_session: Session) -> None:
    _, admin = seed_company(db_session, name="Rezona Otel", admin_email="admin@rezona.example")

    def save(second: str):
        return put_company(
            client,
            admin,
            {"agent": "communication", "tools": [{"tool": "get_product", "endpoint": "https://ota.example/p/{id}"}]},
            {"agent": "product_knowledge", "tools": [{"tool": "get_product", "endpoint": second}]},
        )

    assert save("https://ota.example/p/{id}").status_code == 200
    conflict = save("https://other.example/p/{id}")
    assert conflict.status_code == 422
    assert "get_product has two addresses" in conflict.text


def test_company_admin_selects_agents_and_tools(client: TestClient, db_session: Session) -> None:
    super_admin = seed_super_admin(db_session)
    company, admin = seed_company(db_session, name="Rezona Otel", admin_email="admin@rezona.example")
    _, other = seed_company(db_session, name="Ege Resort", admin_email="ege@ege.example")

    payload = {
        "agents": [{
            "agent": "communication",
            "rules": ["Karşılama şirket adını içersin", "Kapanışta veda etsin"],
            "tools": [
                {"tool": "get_product", "endpoint": "https://ota.example/v1/products/{id}"},
                {"tool": "get_procedure", "endpoint": "https://ota.example/v1/procedures/{call_type}"},
            ],
        }]
    }
    with acting_as(admin):
        saved = client.put("/companies/me/evaluation", json=payload)
        loaded = client.get("/companies/me/evaluation")
        duplicate = client.put(
            "/companies/me/evaluation",
            json={"agents": [
                {"agent": "communication", "tools": [{"tool": "get_product", "endpoint": "https://ota.example/a/{id}"}]},
                {"agent": "communication", "tools": []},
            ]},
        )
        unknown_tool = client.put(
            "/companies/me/evaluation",
            json={"agents": [{"agent": "communication", "tools": [{"tool": "book_room", "endpoint": "https://ota.example/a/{id}"}]}]},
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
    [agent] = saved.json()["agents"]
    assert agent["agent"] == "communication"
    assert agent["rules"] == ["Karşılama şirket adını içersin", "Kapanışta veda etsin"]
    assert agent["tools"] == [
        {"tool": "get_procedure", "endpoint": "https://ota.example/v1/procedures/{call_type}"},
        {"tool": "get_product", "endpoint": "https://ota.example/v1/products/{id}"},
    ]
    assert agent["call_types"] == list(CALL_TYPES)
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
            json={"agents": [{"agent": "communication", "prompt": "Ege kısa karşılama ister.", "tools": []}]},
        )
    with acting_as(admin):
        admin_again = client.get("/companies/me/evaluation")

    assert other_saved.status_code == 200
    assert "prompt" not in other_saved.text
    assert "Ege kısa" not in other_saved.text
    assert admin_again.json()["agents"][0]["rules"] == [
        "Karşılama şirket adını içersin",
        "Kapanışta veda etsin",
    ]
    db_session.expire_all()
    for row in db_session.scalars(select(CompanyAgentBinding)):
        assert row.call_types == list(CALL_TYPES)
        assert row.criteria_overrides == {}


def test_unauthenticated_evaluation_requests_are_rejected(client: TestClient) -> None:
    assert client.get("/companies/me/evaluation").status_code == 401
    assert client.put("/companies/me/evaluation", json={"agents": []}).status_code == 401


def test_a_company_attaches_the_hotel_tool_to_an_agent(client: TestClient, db_session: Session) -> None:
    _, admin = seed_company(db_session, name="Rezona Otel", admin_email="admin@rezona.example")
    _, other = seed_company(db_session, name="Ege Resort", admin_email="ege@ege.example")
    hotel = {"tool": "get_hotel", "endpoint": "https://ota.example/v1/hotels/{hotel_id}"}

    with acting_as(admin):
        assert "get_hotel" in {tool["key"] for tool in client.get("/evaluation/catalog").json()["tools"]}
    saved = put_company(client, admin, {"agent": "product_knowledge", "tools": [hotel]})

    assert saved.status_code == 200
    assert saved.json()["agents"][0]["tools"] == [hotel]
    with acting_as(other):
        assert "ota.example" not in client.get("/companies/me/evaluation").text
