"""Shared steps for the agent settings tests."""

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CatalogAgent, User
from tests.test_company_users import acting_as, user_payload


def create_user(client: TestClient, db_session: Session, admin: User, role: str) -> User:
    email = f"{role}-{admin.company_id}@users.example"
    with acting_as(admin):
        assert client.post("/users", json=user_payload(email=email, role=role)).status_code == 201
    user = db_session.scalar(select(User).where(User.email == email))
    assert user is not None
    return user


def shared_agent(client: TestClient, super_admin: User, key: str) -> dict[str, Any]:
    with acting_as(super_admin):
        response = client.get("/evaluation/agents")
    assert response.status_code == 200
    return next(agent for agent in response.json() if agent["key"] == key)


def put_shared(client: TestClient, super_admin: User, key: str, **changes: Any):
    agent = shared_agent(client, super_admin, key)
    body = {"prompt": agent["prompt"], "criteria": agent["criteria"], "is_ready": agent["is_ready"]}
    with acting_as(super_admin):
        return client.put(f"/evaluation/agents/{key}", json={**body, **changes})


def put_company(client: TestClient, admin: User, *agents: dict[str, Any]):
    with acting_as(admin):
        return client.put("/companies/me/evaluation", json={"agents": list(agents)})


def company_agent(client: TestClient, admin: User, key: str) -> dict[str, Any]:
    with acting_as(admin):
        response = client.get("/companies/me/evaluation")
    assert response.status_code == 200
    return next(agent for agent in response.json()["agents"] if agent["agent"] == key)


def not_ready(session: Session, key: str) -> None:
    """The super admin took the agent out of use."""
    agent = session.get(CatalogAgent, key)
    assert agent is not None
    agent.is_ready = False
    session.commit()


def edited(criteria: list[dict[str, Any]], criterion_id: str, **changes: Any) -> list[dict[str, Any]]:
    """The list as a form sends it back: only the editable fields, one criterion changed."""
    fields = ("criterion_id", "name", "definition", "example_fail", "weight", "mandatory")
    return [
        {**{key: row[key] for key in fields}, **(changes if row["criterion_id"] == criterion_id else {})}
        for row in criteria
    ]


NEW_CRITERION = {
    "name": "Ek hizmetler",
    "definition": "Transfer ve kahvaltı bilgisi doğrudur.",
    "example_fail": "Ücretli transferi ücretsiz söyler.",
    "weight": 1.5,
}
