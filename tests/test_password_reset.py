from datetime import datetime, timedelta, timezone

import pytest

from app.models import UserRole
from app.repositories.user_repository import UserRepository
from app.services import password_reset

EMAIL = "admin@example.com"
OLD = "before-reset"
NEW = "after-reset"


@pytest.fixture
def account(db_session, monkeypatch):
    sent = []
    monkeypatch.setattr(password_reset, "send_link", lambda settings, email, token: sent.append(token))
    user = UserRepository(db_session).add(
        email=EMAIL, full_name="Admin", password=OLD, role=UserRole.SUPER_ADMIN, company_id=None
    )
    db_session.commit()
    return user, sent


def request(client, email=EMAIL):
    return client.post("/auth/forgot-password", json={"email": email})


def reset(client, token, password=NEW):
    return client.post("/auth/reset-password", json={"token": token, "new_password": password})


def login(client, password):
    return client.post("/auth/login", json={"email": EMAIL, "password": password})


def test_reset_revokes_existing_sessions_and_consumes_link(client, account, db_session):
    user, sent = account
    headers = {"Authorization": "Bearer " + login(client, OLD).json()["access_token"]}
    assert client.get("/auth/session", headers=headers).status_code == 200
    response = request(client)
    assert response.status_code == 202
    db_session.refresh(user)
    assert user.reset_digest == password_reset.digest(sent[0])
    assert sent[0] not in response.text
    assert reset(client, sent[0], "short").status_code == 422
    assert reset(client, sent[0]).status_code == 200
    assert reset(client, sent[0]).status_code == 400
    assert client.get("/auth/session", headers=headers).status_code == 401
    assert login(client, OLD).status_code == 401
    fresh = login(client, NEW)
    assert fresh.status_code == 200
    headers = {"Authorization": "Bearer " + fresh.json()["access_token"]}
    assert client.get("/auth/session", headers=headers).status_code == 200


def test_uniform_response_and_cooldown(client, account, db_session):
    user, sent = account
    responses = [request(client, "unknown@example.com"), request(client, EMAIL.upper()), request(client)]
    user.is_active = False
    db_session.commit()
    responses.append(request(client))
    assert len({(r.status_code, r.text) for r in responses}) == 1
    assert len(sent) == 1
    assert reset(client, sent[0]).status_code == 400


def test_expired_invalid_and_replaced_links(client, account, db_session):
    user, sent = account
    request(client)
    user.reset_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()
    assert reset(client, sent[0]).status_code == reset(client, "invalid").status_code == 400
    request(client)
    assert len(sent) == 2
    assert reset(client, sent[0]).status_code == 400
    assert login(client, OLD).status_code == 200


def test_smtp_failure_does_not_reveal_account(client, account, monkeypatch):
    def fail(*args):
        raise OSError

    monkeypatch.setattr(password_reset, "send_link", fail)
    assert request(client).text == request(client, "unknown@example.com").text
