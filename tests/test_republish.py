"""A published scorecard can be corrected and published again. Until then the old one stays visible."""

import uuid

import pytest

from app.models import CallUpload, UserRole
from app.models.call_upload import PublishedCard
from tests.test_calls import acting_as, seed_users, stt, upload  # noqa: F401


class Card:
    """One evaluated call of a representative whose team leader reads the report."""

    def __init__(self, client, session) -> None:
        self.client, self.session = client, session
        self.people = seed_users(session)
        with acting_as(self.people[UserRole.COMPANY_ADMIN]):
            self.team = client.post("/teams", json={"name": "Satış"}).json()["id"]
        self.hr, self.rep = self.people[UserRole.HR], self.people[UserRole.OPERATOR]
        self.hr.team_id = self.rep.team_id = uuid.UUID(self.team)
        with acting_as(self.hr):
            self.id = upload(client, representative_id=str(self.rep.id)).json()["call_id"]
        record = session.get(CallUpload, uuid.UUID(self.id))
        record.evaluation_phase = "complete"
        record.evaluation_draft = {"overall_score": 65, "agents": [
            {"agent": "communication", "criteria": [{"criterion_id": "COM1", "score": 3, "reason": "AI"}]}]}
        session.commit()

    def draft(self) -> dict:
        return self.client.get(f"/calls/{self.id}/evaluation/draft").json()

    def publish(self, version: str | None = None) -> int:
        return self.client.post(
            f"/calls/{self.id}/evaluation/publish", params={"version": version or self.draft()["version"]}
        ).status_code

    def save(self, score: int) -> None:
        assert self.client.put(f"/calls/{self.id}/evaluation/draft", json={"agents": [
            {"agent": "communication", "criteria": [{"criterion_id": "COM1", "score": score, "reason": "elle"}]}
        ]}).status_code == 200

    def seen(self) -> tuple:
        """What the representative, the team report and the list for the company report show."""
        with acting_as(self.rep):
            own = [row["score"] for row in self.client.get("/me/scorecards").json()]
            assert self.client.get(f"/me/scorecards/{self.id}").status_code in (200, 404)
        with acting_as(self.hr):
            report = self.client.get(f"/teams/{self.team}/report").json()
            listed = self.client.get("/calls").json()[0]["published_score"]
        return own, report["average_score"], len(report["calls"]), listed


@pytest.fixture
def card(client, db_session, stt) -> Card:  # noqa: F811
    return Card(client, db_session)


def test_a_correction_is_seen_only_after_it_is_published(card) -> None:
    assert card.seen() == ([], None, 0, None)
    with acting_as(card.hr):
        assert card.publish() == 201
        card.save(2)
        draft = card.draft()
        assert (draft["overall_score"], draft["published_score"], draft["unpublished_changes"]) == (40, 65, True)
    assert card.seen() == ([65], 65, 1, 65)

    with acting_as(card.people[UserRole.COMPANY_ADMIN]):
        assert card.publish() == 201
        assert (card.draft()["published_score"], card.draft()["unpublished_changes"]) == (40, False)
    assert card.seen() == ([40], 40, 1, 40)
    stored = card.session.get(PublishedCard, uuid.UUID(card.id))
    assert stored.approved_by == card.people[UserRole.COMPANY_ADMIN].id


def test_a_refused_publication_keeps_the_last_one(card) -> None:
    with acting_as(card.hr):
        first = card.draft()["version"]
        assert card.publish() == 201
        assert card.publish() == 409  # the same content
        card.save(2)
        assert card.publish(first) == 409  # a screen from before the edit
    with acting_as(card.rep):
        assert card.client.post(f"/calls/{card.id}/evaluation/publish?version=x").status_code == 403
    outsider = seed_users(card.session, "Baska Otel")[UserRole.HR]
    with acting_as(outsider):
        assert card.client.post(f"/calls/{card.id}/evaluation/publish?version=x").status_code == 404
    assert card.seen() == ([65], 65, 1, 65)


def test_a_card_that_was_never_published_has_no_published_score(card) -> None:
    with acting_as(card.hr):
        draft = card.draft()
    assert (draft["published"], draft["published_score"], draft["unpublished_changes"]) == (False, None, False)


def test_only_the_super_admin_sees_the_agent_traces(card, db_session) -> None:
    """Prompts and raw AI answers, with the scores before a correction, are for the super admin only."""
    record = db_session.get(CallUpload, uuid.UUID(card.id))
    record.evaluation_draft = {**record.evaluation_draft, "agent_traces": [{"agent": "communication"}]}
    db_session.commit()
    with acting_as(card.hr):
        assert card.publish() == 201
        assert card.draft()["unpublished_changes"] is False
        assert "agent_traces" not in card.client.get(f"/calls/{card.id}/evaluation/versions/1").json()
    with acting_as(card.rep):
        assert "agent_traces" not in card.client.get(f"/me/scorecards/{card.id}").json()
