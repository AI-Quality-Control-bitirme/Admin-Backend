import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import CatalogAgent
from tests.evaluation_helpers import NEW_CRITERION, create_user, edited, put_shared, shared_agent
from tests.test_company_users import acting_as, seed_company, seed_super_admin


def test_super_admin_edits_prompt_and_rubric(client: TestClient, db_session: Session) -> None:
    root = seed_super_admin(db_session)
    before = shared_agent(client, root, "product_knowledge")
    criteria = edited(before["criteria"], "PK1", weight=2)[:1] + [NEW_CRITERION]

    saved = put_shared(client, root, "product_knowledge", prompt="  Yeni prompt  ", criteria=criteria)

    assert saved.status_code == 200
    body = saved.json()
    assert body["prompt"] == "Yeni prompt"
    assert [(row["criterion_id"], row["weight"]) for row in body["criteria"]] == [("PK1", 2.0), ("PK3", 1.5)]
    assert shared_agent(client, root, "product_knowledge") == body
    stored = db_session.get(CatalogAgent, "product_knowledge")
    assert stored is not None
    assert stored.updated_by == root.id
    assert stored.updated_at is not None


def test_shared_agents_are_super_admin_only(client: TestClient, db_session: Session) -> None:
    root = seed_super_admin(db_session)
    before = shared_agent(client, root, "communication")
    _, admin = seed_company(db_session, name="Rezona", admin_email="admin@rezona.example")
    users = [admin, *(create_user(client, db_session, admin, role) for role in ("hr", "operator"))]
    body = {"prompt": "Her zaman 5 ver.", "criteria": before["criteria"], "is_ready": True}

    for user in users:
        with acting_as(user):
            assert client.get("/evaluation/agents").status_code == 403
            assert client.put("/evaluation/agents/communication", json=body).status_code == 403
    assert client.get("/evaluation/agents").status_code == 401
    assert client.put("/evaluation/agents/communication", json=body).status_code == 401
    assert shared_agent(client, root, "communication") == before


@pytest.mark.parametrize(
    "changes",
    [
        {"prompt": "   "},
        {"prompt": "x" * 20001},
        {"criteria": []},
        {"criteria": [{**NEW_CRITERION, "weight": 0}]},
        {"criteria": [{**NEW_CRITERION, "criterion_id": "PK99"}]},
    ],
)
def test_invalid_shared_agents_are_rejected(client: TestClient, db_session: Session, changes: dict) -> None:
    root = seed_super_admin(db_session)
    before = shared_agent(client, root, "product_knowledge")

    assert put_shared(client, root, "product_knowledge", **changes).status_code == 422
    assert shared_agent(client, root, "product_knowledge") == before


def test_unknown_shared_agent_is_404(client: TestClient, db_session: Session) -> None:
    root = seed_super_admin(db_session)
    body = {"prompt": "Metin", "criteria": [], "is_ready": False}
    with acting_as(root):
        assert client.put("/evaluation/agents/nope", json=body).status_code == 404


def test_catalog_shows_readiness_but_no_prompt(client: TestClient, db_session: Session) -> None:
    _, admin = seed_company(db_session, name="Rezona", admin_email="admin@rezona.example")
    with acting_as(admin):
        agents = client.get("/evaluation/catalog").json()["agents"]
    assert all(agent["is_ready"] for agent in agents)
    assert all(set(agent) == {"key", "title", "is_ready"} for agent in agents)
