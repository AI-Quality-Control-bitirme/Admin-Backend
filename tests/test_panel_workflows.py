import uuid

from app.models import CallUpload, UserRole
from tests.test_calls import MP3_BYTES, acting_as, seed_users, stt, upload  # noqa: F401


def test_upload_scope_history_and_contract(client, db_session, stt):
    local = seed_users(db_session)
    other = seed_users(db_session, "Other")
    operator = local[UserRole.OPERATOR]
    schema = client.get("/openapi.json").json()
    route = schema["paths"]["/calls"]["post"]
    ref = route["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"]
    required = schema["components"]["schemas"][ref.split("/")[-1]]["required"]
    assert "representative_id" in required
    assert "product_id" in required
    assert route["security"]
    with acting_as(local[UserRole.HR]):
        assert client.get("/representatives").json() == [{"id": str(operator.id), "full_name": "operator"}]
        assert client.post("/calls", files={"audio": ("a.mp3", MP3_BYTES)}).status_code == 422
        for invalid in [local[UserRole.HR], other[UserRole.OPERATOR]]:
            assert upload(client, representative_id=str(invalid.id)).status_code == 403
        assert not stt.requests
        result = upload(client).json()
        status = client.get("/calls/" + result["call_id"]).json()
        history = client.get("/calls").json()[0]
        for key in ("representative_id", "representative_name", "correlation_id"):
            assert status[key] == history[key] == result[key]
        operator.is_active = False
        db_session.commit()
        assert client.get("/representatives").json() == []
        assert upload(client).status_code == 403


def test_directory_login_and_membership(client, db_session):
    local = seed_users(db_session)
    other = seed_users(db_session, "Other")
    with acting_as(other[UserRole.COMPANY_ADMIN]):
        foreign = client.post("/teams", json={"name": "Sales"}).json()["id"]
    with acting_as(local[UserRole.COMPANY_ADMIN]):
        team = client.post("/teams", json={"name": "Sales"}).json()["id"]
        assert client.post("/teams", json={"name": "Sales"}).status_code == 409
        data = dict(full_name="Test Member", role="operator", email="member@example.com",
                    team_id=foreign, is_active=True)
        credentials = dict(email=data["email"], password="valid-password")
        assert client.post("/users", json={**data, **credentials}).status_code == 403
        data["team_id"] = None
        created = client.post("/users", json={**data, **credentials})
        assert created.status_code == 201
        path = "/users/" + created.json()["id"]
        data["team_id"] = team
        assert client.put("/users/" + str(other[UserRole.OPERATOR].id), json=data).status_code == 404
        assert client.put(path, json={**data, "role": "company_admin"}).status_code == 403
        assert client.put(path, json=data).status_code == 200
        assert client.put(path, json={**data, "team_id": foreign}).status_code == 403
        db_session.expire_all()
        assert client.get("/teams").json() == [{"id": team, "name": "Sales"}]
        members = client.get("/users").json()
        assert [u["team_id"] for u in members if u["email"] == data["email"]] == [team]
    login = client.post("/auth/login", json=credentials)
    assert login.status_code == 200
    headers = {"Authorization": "Bearer " + login.json()["access_token"]}
    assert client.get("/teams", headers=headers).json()[0]["id"] == team
    assert client.get("/users", headers=headers).status_code == 403


def test_reports_exclude_drafts_other_operators_and_other_teams(client, db_session, stt):
    people = seed_users(db_session)
    admin, hr, rep = (people[r] for r in (UserRole.COMPANY_ADMIN, UserRole.HR, UserRole.OPERATOR))
    with acting_as(admin):
        team, other = [client.post("/teams", json={"name": n}).json()["id"] for n in ("A", "B")]
        hr.team_id = rep.team_id = uuid.UUID(team)
        db_session.commit()
        second = client.post("/users", json=dict(
            full_name="Other", email="other@example.com", role="operator", team_id=other,
            password="other-password",
        )).json()["id"]
        calls = []
        for owner, score in [(rep.id, 80), (rep.id, 90), (second, 30), (rep.id, 0)]:
            key = upload(client, representative_id=str(owner)).json()["call_id"]
            record = db_session.get(CallUpload, uuid.UUID(key))
            record.evaluation_phase = "complete"
            record.evaluation_draft = {"overall_score": score, "agents": []}
            db_session.commit()
            calls.append(key)

    def publish(key):
        version = client.get(f"/calls/{key}/evaluation/draft").json()["version"]
        return f"/calls/{key}/evaluation/publish?version={version}"

    with acting_as(rep):
        assert client.post(f"/calls/{calls[0]}/evaluation/publish?version=x").status_code == 403
    with acting_as(admin):
        assert client.post(f"/calls/{calls[0]}/evaluation/publish?version=old").status_code == 409
        for key in calls[:3]:
            assert client.post(publish(key)).status_code == 201
        assert client.post(publish(calls[0])).status_code == 409
        db_session.get(CallUpload, uuid.UUID(calls[0])).evaluation_draft = {"overall_score": 1}
        db_session.commit()
    with acting_as(rep):
        assert {row["call_id"] for row in client.get("/me/scorecards").json()} == set(calls[:2])
        assert client.get("/me/scorecards/" + calls[0]).json()["overall_score"] == 80
        for key in calls[2:]:
            assert client.get("/me/scorecards/" + key).status_code == 404
        assert client.get(f"/teams/{team}/report").status_code == 403
    with acting_as(hr):
        report = client.get(f"/teams/{team}/report").json()
        assert report["average_score"] == 85
        assert {row["call_id"] for row in report["calls"]} == set(calls[:2])
        assert client.get(f"/teams/{other}/report").status_code == 403
        assert client.get("/me/scorecards").status_code == 403
