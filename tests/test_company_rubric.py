import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import CompanyAgentBinding
from tests.evaluation_helpers import (
    NEW_CRITERION,
    company_agent,
    create_user,
    edited,
    put_company,
    not_ready,
    put_shared,
    shared_agent,
)
from tests.test_company_users import acting_as, seed_company, seed_super_admin

PK = "product_knowledge"


@pytest.fixture
def admin(client: TestClient, db_session: Session):
    _, user = seed_company(db_session, name="Rezona", admin_email="admin@rezona.example")
    assert put_company(client, user, {"agent": PK}).status_code == 200
    return user


@pytest.fixture
def root(db_session: Session):
    return seed_super_admin(db_session)


def rows(agent: dict) -> dict[str, dict]:
    return {row["criterion_id"]: row for row in agent["criteria"]}


def set_weight(client: TestClient, admin, weight: float):
    criteria = company_agent(client, admin, PK)["criteria"]
    return put_company(client, admin, {"agent": PK, "criteria": edited(criteria, "PK1", weight=weight)})


def test_company_weight_changes_only_that_company(client, db_session, admin) -> None:
    _, other = seed_company(db_session, name="Ege Tur", admin_email="admin@ege.example")
    assert put_company(client, other, {"agent": PK}).status_code == 200

    assert set_weight(client, admin, 3).status_code == 200

    mine = rows(company_agent(client, admin, PK))
    assert (mine["PK1"]["weight"], mine["PK1"]["source"], mine["PK1"]["shared"]["weight"]) == (3.0, "changed", 1.0)
    assert mine["PK2"]["source"] == "inherited"
    theirs = rows(company_agent(client, other, PK))
    assert (theirs["PK1"]["weight"], theirs["PK1"]["source"]) == (1.0, "inherited")


def test_shared_correction_reaches_a_company_with_its_own_weight(client, admin, root) -> None:
    set_weight(client, admin, 3)
    shared = shared_agent(client, root, PK)["criteria"]

    assert put_shared(client, root, PK, criteria=edited(shared, "PK1", definition="Düzeltildi")).status_code == 200

    mine = rows(company_agent(client, admin, PK))["PK1"]
    assert (mine["definition"], mine["weight"]) == ("Düzeltildi", 3.0)


def test_shared_criterion_added_while_the_form_was_open_is_kept(client, admin, root) -> None:
    form = company_agent(client, admin, PK)["criteria"]
    shared = shared_agent(client, root, PK)["criteria"]
    put_shared(client, root, PK, criteria=[*shared, NEW_CRITERION])

    saved = put_company(client, admin, {"agent": PK, "criteria": edited(form, "PK1", weight=2)})

    assert saved.status_code == 200
    assert rows(company_agent(client, admin, PK))["PK3"]["source"] == "inherited"


def test_saving_without_the_new_fields_keeps_rubric_and_call_types(client, admin) -> None:
    criteria = company_agent(client, admin, PK)["criteria"]
    put_company(
        client, admin,
        {"agent": PK, "criteria": edited(criteria, "PK1", weight=3), "call_types": ["booking"]},
    )

    assert put_company(client, admin, {"agent": PK, "rules": ["Yeni kural"], "tools": []}).status_code == 200

    agent = company_agent(client, admin, PK)
    assert (agent["rules"], agent["call_types"]) == (["Yeni kural"], ["booking"])
    assert rows(agent)["PK1"]["weight"] == 3.0


def test_company_can_add_remove_and_restore_criteria(client, admin) -> None:
    pk1, pk2 = edited(company_agent(client, admin, PK)["criteria"], "")

    put_company(client, admin, {"agent": PK, "criteria": [pk1, NEW_CRITERION], "removed_criteria": ["PK2"]})
    agent = company_agent(client, admin, PK)
    assert [(row["criterion_id"], row["source"]) for row in agent["criteria"]] == [
        ("PK1", "inherited"), ("PK101", "added"),
    ]
    assert rows(agent)["PK101"]["shared"] is None
    assert [row["criterion_id"] for row in agent["removed_criteria"]] == ["PK2"]

    put_company(client, admin, {"agent": PK, "criteria": [pk1, pk2]})
    agent = company_agent(client, admin, PK)
    assert [(row["criterion_id"], row["source"]) for row in agent["criteria"]] == [
        ("PK1", "inherited"), ("PK2", "inherited"),
    ]
    assert agent["removed_criteria"] == []


def test_agent_that_is_not_ready_cannot_be_activated(client, db_session, admin) -> None:
    not_ready(db_session, "sales")
    assert put_company(client, admin, {"agent": PK}, {"agent": "sales"}).status_code == 422
    db_session.add(CompanyAgentBinding(company_id=admin.company_id, agent_key="sales"))
    db_session.commit()

    assert put_company(client, admin, {"agent": PK}, {"agent": "sales"}).status_code == 200


@pytest.mark.parametrize(
    "changes",
    [
        {"criteria": [{**NEW_CRITERION, "weight": 0}]},
        {"criteria": [{**NEW_CRITERION, "criterion_id": "PK77"}]},
        {"criteria": [], "removed_criteria": ["PK1", "PK2"]},
        {"call_types": []},
        {"call_types": ["chat"]},
        {"call_types": ["booking", "booking"]},
    ],
)
def test_invalid_company_settings_are_rejected_and_nothing_is_stored(client, admin, changes: dict) -> None:
    before = company_agent(client, admin, PK)

    response = put_company(client, admin, {"agent": "communication"}, {"agent": PK, "rules": ["x"], **changes})

    assert response.status_code == 422
    assert company_agent(client, admin, PK) == before


def test_only_company_admin_edits_the_rubric(client, db_session, admin, root) -> None:
    users = [root, *(create_user(client, db_session, admin, role) for role in ("hr", "operator"))]
    for user in users:
        assert put_company(client, user, {"agent": PK}).status_code == 403


def test_company_never_receives_the_prompt(client, admin, root) -> None:
    prompt = shared_agent(client, root, PK)["prompt"]
    agent = company_agent(client, admin, PK)
    assert "prompt" not in agent
    assert prompt not in str(agent)
