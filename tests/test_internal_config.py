import uuid

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.main import app
from app.models import CompanyAgentBinding, CompanyAgentTool, EvaluationConfigSnapshot
from tests.evaluation_helpers import (
    company_agent,
    edited,
    put_company,
    not_ready,
    put_shared,
    shared_agent,
)
from tests.test_company_users import acting_as, seed_company, seed_super_admin

TOKEN = "test-service-token-0123456789-abcdef"
PK = "product_knowledge"


@pytest.fixture(autouse=True)
def service_token():
    app.dependency_overrides[get_settings] = lambda: Settings(service_token=SecretStr(TOKEN))
    yield
    app.dependency_overrides.pop(get_settings, None)


@pytest.fixture
def root(db_session: Session):
    return seed_super_admin(db_session)


@pytest.fixture
def admin(client: TestClient, db_session: Session):
    _, user = seed_company(db_session, name="Rezona", admin_email="admin@rezona.example")
    assert put_company(client, user, {"agent": PK}).status_code == 200
    return user


def url(company_id) -> str:
    return f"/internal/companies/{company_id}/evaluation-config"


def config(client: TestClient, admin) -> dict:
    response = client.get(url(admin.company_id), headers={"X-Service-Token": TOKEN})
    assert response.status_code == 200, response.text
    return response.json()


def snapshots(db_session: Session) -> list[EvaluationConfigSnapshot]:
    return list(db_session.scalars(select(EvaluationConfigSnapshot)))


def test_config_merges_shared_agent_and_company_settings(client, db_session, admin, root) -> None:
    criteria = company_agent(client, admin, PK)["criteria"]
    put_company(client, admin, {
        "agent": PK,
        "rules": ["Fiyatı karşılaştır"],
        "tools": [{"tool": "get_product", "endpoint": "https://ota.example/v1/products/{id}"}],
        "criteria": edited(criteria, "PK1", weight=3),
        "call_types": ["booking", "enquiry"],
    })

    body = config(client, admin)

    assert (body["company_id"], body["company_name"]) == (str(admin.company_id), "Rezona")
    assert body["tool_endpoints"] == {"get_product": "https://ota.example/v1/products/{id}"}
    [agent] = body["agents"]
    assert (agent["key"], agent["title"], agent["requires_company_data"]) == (PK, "Ürün ve fiyat", True)
    assert agent["prompt"] == shared_agent(client, root, PK)["prompt"]
    assert [(row["criterion_id"], row["weight"]) for row in agent["criteria"]] == [("PK1", 3.0), ("PK2", 1.0)]
    assert set(agent["criteria"][0]) == {"criterion_id", "name", "definition", "example_fail", "weight", "mandatory"}
    assert (agent["rules"], agent["tools"]) == (["Fiyatı karşılaştır"], ["get_product"])
    assert agent["call_types"] == ["enquiry", "booking"]


def test_tool_addresses_of_every_agent_are_sent_once(client, db_session, admin) -> None:
    not_ready(db_session, "procedure")
    """The precheck looks things up for the whole call, also with the tool of an agent that is not ready."""
    def tool(key: str, endpoint: str) -> CompanyAgentTool:
        return CompanyAgentTool(tool_key=key, endpoint=endpoint)

    assert config(client, admin)["tool_endpoints"] == {}
    [ready] = db_session.scalars(select(CompanyAgentBinding))
    ready.tools = [tool("get_product", "https://ota.example/p/{id}")]
    db_session.add(CompanyAgentBinding(company_id=admin.company_id, agent_key="procedure", tools=[
        tool("get_procedure", "https://ota.example/s/{call_type}"),
        tool("get_product", "https://old.example/p/{id}"),  # saved before one address was the rule
    ]))
    db_session.commit()

    assert config(client, admin)["tool_endpoints"] == {
        "get_procedure": "https://ota.example/s/{call_type}",
        "get_product": "https://ota.example/p/{id}",
    }


def test_only_active_and_ready_agents_are_listed(client, db_session, admin) -> None:
    not_ready(db_session, "sales")
    db_session.add(CompanyAgentBinding(company_id=admin.company_id, agent_key="sales"))
    db_session.commit()
    assert [agent["key"] for agent in config(client, admin)["agents"]] == [PK]


def test_agent_without_criteria_is_left_out(client, admin, root) -> None:
    form = edited(company_agent(client, admin, PK)["criteria"], "")
    put_company(client, admin, {"agent": PK, "criteria": form[1:], "removed_criteria": ["PK1"]})
    put_shared(client, root, PK, criteria=form[:1])

    assert config(client, admin)["agents"] == []


def test_config_version_follows_the_settings(client, db_session, admin, root) -> None:
    _, other = seed_company(db_session, name="Ege Tur", admin_email="admin@ege.example")
    put_company(client, other, {"agent": PK})
    mine, theirs = config(client, admin)["config_version"], config(client, other)["config_version"]
    assert config(client, admin)["config_version"] == mine
    assert len(mine) == 64
    assert len(snapshots(db_session)) == 2

    put_company(client, admin, {"agent": PK, "rules": ["Yeni"]})
    assert config(client, admin)["config_version"] != mine
    assert config(client, other)["config_version"] == theirs
    put_company(client, admin, {"agent": PK, "rules": []})
    assert config(client, admin)["config_version"] == mine
    assert len(snapshots(db_session)) == 3

    put_shared(client, root, PK, prompt="Başka prompt")
    assert config(client, admin)["config_version"] != mine
    assert config(client, other)["config_version"] != theirs


def test_snapshot_keeps_the_settings_that_were_served(client, db_session, admin) -> None:
    body = config(client, admin)
    [snapshot] = snapshots(db_session)
    assert snapshot.config_version == body.pop("config_version")
    assert snapshot.company_id == admin.company_id
    assert snapshot.config == body


@pytest.mark.parametrize("headers", [{}, {"X-Service-Token": "wrong"}, {"X-Service-Token": "ş".encode()}])
def test_service_token_is_required(client, admin, headers: dict) -> None:
    assert client.get(url(admin.company_id), headers=headers).status_code == 401


def test_a_signed_in_super_admin_still_needs_the_service_token(client, admin, root) -> None:
    with acting_as(root):
        assert client.get(url(admin.company_id)).status_code == 401


def test_endpoint_is_closed_without_a_configured_token(client, admin) -> None:
    app.dependency_overrides[get_settings] = lambda: Settings(service_token=None)
    assert client.get(url(admin.company_id), headers={"X-Service-Token": ""}).status_code == 503


def test_unknown_company_is_404(client) -> None:
    assert client.get(url(uuid.uuid4()), headers={"X-Service-Token": TOKEN}).status_code == 404


def test_short_service_tokens_are_refused_and_empty_means_unset() -> None:
    with pytest.raises(ValueError):
        Settings(service_token=SecretStr("short"))
    assert Settings(service_token="").service_token is None
