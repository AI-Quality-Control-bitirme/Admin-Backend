"""A result the AI is not sure of is not published, and does not count, until a person confirms it (SCRUM-117)."""

import json
import uuid

import pytest
from sqlalchemy import select

from app.models import CallUpload, User, UserRole
from app.models.call_upload import EvaluationVersion
from app.services.evaluation_queue import run_pending_jobs_once
from tests.test_calls import acting_as, seed_users, stt  # noqa: F401
from tests.test_evaluation_queue import aip, analyst, client_with_aip  # noqa: F401
from tests.test_evaluation_versions import Desk, desk  # noqa: F401
from tests.test_republish import Card, card  # noqa: F401

NO_TYPE = {
    "call_type": None, "detected_call_type": None, "overall_score": None, "coverage": None,
    "agents": [], "review_required": True, "review_reasons": [{"code": "call_type_not_identified"}],
}
MANDATORY = {"code": "mandatory_not_assessed", "agent": "communication", "criterion_id": "COM1", "criterion_name": "Karşılama"}
INVALID = {**MANDATORY, "code": "invalid_result", "criterion_id": "COM2"}
NO_RESULT = {"code": "agent_without_result", "agent": "communication"}
NO_FINAL_CHECK = {"code": "agent_without_result", "agent": "final_check"}
NO_DATA = {"code": "company_data_missing", "tools": ["get_product"]}


def rows(**scores) -> list[dict]:
    return [{"agent": "communication", "criteria": [
        {"criterion_id": key, "score": score, "reason": "Neden"} for key, score in scores.items()
    ]}]


def sent_types(desk: Desk) -> list:
    return [json.loads(request.content)["call_type"] for request in desk.aip.requests]


def select_type(desk: Desk, call_type: str, **answer) -> None:
    desk.aip.body = {
        "call_id": desk.id, "call_type": call_type, "detected_call_type": None, "overall_score": 80.0,
        "coverage": 100.0, "review_required": False, "review_reasons": [], "agents": rows(COM1=4), **answer,
    }
    response = desk.client.post(f"/calls/{desk.id}/evaluation/rerun", json={"call_type": call_type})
    assert response.status_code == 200, response.text
    run_pending_jobs_once(session=desk.session)


@pytest.fixture
def unscored(desk) -> Desk:  # noqa: F811
    """A call whose type the AI did not find."""
    desk.rerun(None, call_id=desk.id, **NO_TYPE)
    return desk


def test_a_call_without_a_type_is_ready_to_open_but_not_to_publish(unscored) -> None:
    draft = unscored.draft()
    assert (draft["call_type"], draft["overall_score"], draft["review_reasons"]) == (None, None, NO_TYPE["review_reasons"])
    assert unscored.client.get(f"/calls/{unscored.id}").json()["stage"] == "evaluation_complete"
    [item] = unscored.client.get("/calls").json()
    assert (item["scorecard_ready"], item["overall_score"], item["review_required"]) == (True, None, True)

    path = f"/calls/{unscored.id}/evaluation/publish"
    for confirm in ("false", "true"):
        refused = unscored.client.post(path, params={"version": draft["version"], "confirm_review": confirm})
        assert refused.status_code == 409
    assert unscored.client.get("/calls").json()[0]["published_score"] is None


def test_the_selected_type_is_sent_and_kept_apart_from_the_result_of_the_ai(unscored) -> None:
    select_type(unscored, "cancellation")

    record = unscored.session.get(CallUpload, uuid.UUID(unscored.id))
    assert record.selected_call_type == "cancellation"
    draft = unscored.draft()
    assert (draft["call_type"], draft["detected_call_type"], draft["overall_score"]) == ("cancellation", None, 80.0)
    first = unscored.version(2)
    assert (first["call_type"], first["overall_score"]) == (None, None)

    unscored.rerun(70.0)  # without a type: the selection of the person stays
    assert sent_types(unscored) == [None, None, "cancellation", "cancellation"]


def test_a_version_brings_back_its_own_selected_type(unscored) -> None:
    select_type(unscored, "booking")
    select_type(unscored, "complaint")

    assert unscored.use(3).status_code == 200
    unscored.rerun(70.0)
    assert unscored.use(2).status_code == 200  # the AI found no type here, and nobody had selected one
    unscored.rerun(70.0)

    assert sent_types(unscored)[-2:] == ["booking", None]


def test_a_failed_evaluation_with_the_selected_type_keeps_the_result_before_it(unscored) -> None:
    unscored.aip.down = True
    assert unscored.client.post(
        f"/calls/{unscored.id}/evaluation/rerun", json={"call_type": "booking"}
    ).status_code == 200
    for _ in range(3):
        run_pending_jobs_once(session=unscored.session)

    draft = unscored.draft()
    assert (draft["version_number"], draft["call_type"], draft["review_reasons"]) == (2, None, NO_TYPE["review_reasons"])
    assert unscored.client.get(f"/calls/{unscored.id}").json()["error_message"]
    assert unscored.session.get(CallUpload, uuid.UUID(unscored.id)).selected_call_type is None


def test_only_the_five_types_can_be_selected_and_only_by_the_managers_of_the_company(unscored) -> None:
    path = f"/calls/{unscored.id}/evaluation/rerun"
    for body in ({"call_type": "wrong_number"}, {"call_type": "booking", "score": 100}):
        assert unscored.client.post(path, json=body).status_code == 422

    people = seed_users(unscored.session, "Baska Otel")
    people[UserRole.SUPER_ADMIN] = unscored.session.scalar(select(User).where(User.role == UserRole.SUPER_ADMIN))
    for role, status in ((UserRole.HR, 404), (UserRole.COMPANY_ADMIN, 404), (UserRole.OPERATOR, 403), (UserRole.SUPER_ADMIN, 403)):
        with acting_as(people[role]):
            assert unscored.client.post(path, json={"call_type": "booking"}).status_code == status
    assert unscored.session.get(CallUpload, uuid.UUID(unscored.id)).selected_call_type is None


def flag(card: Card, *reasons, agents=None, **draft) -> None:  # noqa: F811
    record = card.session.get(CallUpload, uuid.UUID(card.id))
    record.evaluation_draft = {
        "overall_score": 60, "coverage": 50.0, "review_required": True, "agents": agents or rows(COM1=3),
        "review_reasons": list(reasons), **draft,
    }
    card.session.commit()


def publish(card: Card, **params) -> int:  # noqa: F811
    return card.client.post(
        f"/calls/{card.id}/evaluation/publish", params={"version": card.draft()["version"], **params}
    ).status_code


@pytest.mark.parametrize("reason", [MANDATORY, INVALID, NO_RESULT, NO_FINAL_CHECK, NO_DATA], ids=lambda r: f"{r['code']}-{r.get('agent')}")
def test_a_flagged_card_counts_only_after_a_person_confirmed_it(card, reason) -> None:  # noqa: F811
    flag(card, reason)
    with acting_as(card.hr):
        assert publish(card) == 409
        assert publish(card, confirm_review=False) == 409
    assert card.seen() == ([], None, 0, None)

    with acting_as(card.hr):
        assert publish(card, confirm_review=True) == 201
    assert card.seen() == ([60], 60, 1, 60)


def test_a_flagged_card_from_before_the_reasons_also_needs_the_confirmation(card) -> None:  # noqa: F811
    flag(card)
    record = card.session.get(CallUpload, uuid.UUID(card.id))
    record.evaluation_draft = {k: v for k, v in record.evaluation_draft.items() if k not in ("review_reasons", "coverage")}
    card.session.commit()
    with acting_as(card.hr):
        card.save(4)
        assert card.draft()["review_required"] is True
        assert publish(card) == 409
        assert publish(card, confirm_review=True) == 201


def test_a_card_without_a_reason_is_published_without_a_confirmation(card) -> None:  # noqa: F811
    flag(card, review_required=False)
    with acting_as(card.hr):
        assert publish(card) == 201


def edit(card: Card, **scores) -> dict:  # noqa: F811
    response = card.client.put(f"/calls/{card.id}/evaluation/draft", json={"agents": rows(**scores)})
    assert response.status_code == 200, response.text
    return response.json()


def test_scoring_the_empty_criterion_removes_its_reason_and_raises_the_coverage(card) -> None:  # noqa: F811
    agents = rows(COM1=None, COM2=None, COM3=4)
    agents[0]["criteria"][0]["weight"] = 2
    flag(card, MANDATORY, INVALID, agents=agents)
    with acting_as(card.hr):
        draft = edit(card, COM1=5)
        assert (draft["review_reasons"], draft["review_required"], draft["coverage"]) == ([INVALID], True, 75.0)
        draft = edit(card, COM2=3)
        assert (draft["review_reasons"], draft["review_required"], draft["coverage"]) == ([], False, 100.0)
        assert publish(card) == 201


def test_an_agent_without_a_result_stays_a_reason_until_all_its_criteria_are_scored(card) -> None:  # noqa: F811
    flag(card, NO_RESULT, agents=rows(COM1=None, COM2=None))
    with acting_as(card.hr):
        assert edit(card, COM1=5)["review_reasons"] == [NO_RESULT]
        assert edit(card, COM2=5)["review_reasons"] == []


def test_a_score_does_not_remove_a_reason_that_is_not_about_a_criterion(card) -> None:  # noqa: F811
    flag(card, NO_FINAL_CHECK, NO_DATA)
    with acting_as(card.hr):
        assert edit(card, COM1=5)["review_reasons"] == [NO_FINAL_CHECK, NO_DATA]


def test_a_reason_comes_back_when_the_score_is_taken_away_again(desk) -> None:  # noqa: F811
    desk.rerun(
        80.0, call_id=desk.id, agents=rows(COM1=None, COM2=4), coverage=50.0,
        review_required=True, review_reasons=[MANDATORY],
    )
    def save(score):
        response = desk.client.put(f"/calls/{desk.id}/evaluation/draft", json={"agents": rows(COM1=score)})
        return response.json()["review_reasons"], response.json()["review_required"], response.json()["coverage"]

    assert save(5) == ([], False, 100.0)
    assert save(None) == ([MANDATORY], True, 50.0)
    version = desk.session.query(EvaluationVersion).filter_by(number=2).one()
    assert version.ai_result["review_reasons"] == [MANDATORY]
