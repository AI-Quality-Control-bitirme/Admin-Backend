from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.core.security import verify_password
from app.main import app
from app.models import Company, User
from app.schemas.company import CompanyRegister
from app.services.registration_service import RegistrationService


@contextmanager
def acting_as(user: User) -> Iterator[None]:
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def seed_company(
    db_session: Session,
    *,
    name: str,
    admin_email: str,
    admin_name: str = "Şirket Yöneticisi",
) -> tuple[Company, User]:
    service = RegistrationService(db_session)
    return service.register_company(
        CompanyRegister(
            company_name=name,
            admin_full_name=admin_name,
            admin_email=admin_email,
            admin_password="guclu-parola-1",
        )
    )


def seed_super_admin(db_session: Session, email: str = "root@platform.example") -> User:
    return RegistrationService(db_session).create_super_admin(
        email=email,
        full_name="Platform Admin",
        password="super-guclu-parola",
    )


def user_payload(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "full_name": "Selin Demir",
        "email": "Selin@Rezona.example",
        "password": "guclu-parola-2",
        "role": "hr",
    }
    body.update(overrides)
    return body


@pytest.mark.parametrize("role", ["hr", "operator"])
def test_company_admin_can_create_hr_and_operator(
    client: TestClient, db_session: Session, role: str
) -> None:
    company, admin = seed_company(
        db_session, name="Rezona Otel", admin_email="admin@rezona.example"
    )

    with acting_as(admin):
        response = client.post(
            "/users",
            json=user_payload(role=role, email=f"{role}@Rezona.example"),
        )

    assert response.status_code == 201
    body = response.json()
    assert body["role"] == role
    assert body["email"] == f"{role}@rezona.example"
    assert body["company_id"] == str(company.id)
    assert body["is_active"] is True
    assert "password" not in str(body)

    saved = db_session.scalar(select(User).where(User.email == f"{role}@rezona.example"))
    assert saved is not None
    assert saved.company_id == company.id
    assert saved.password_hash != "guclu-parola-2"
    assert verify_password("guclu-parola-2", saved.password_hash)


@pytest.mark.parametrize("forbidden_role", ["company_admin", "super_admin"])
def test_company_admin_cannot_assign_elevated_roles(
    client: TestClient, db_session: Session, forbidden_role: str
) -> None:
    _, admin = seed_company(
        db_session, name="Rezona Otel", admin_email="admin@rezona.example"
    )

    with acting_as(admin):
        response = client.post("/users", json=user_payload(role=forbidden_role))

    assert response.status_code == 403
    assert len(db_session.scalars(select(User)).all()) == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"role": "unknown_role"},
        {"full_name": "   "},
        {"email": "not-an-email"},
        {"password": "short"},
        {"password": "ş" * 40},
    ],
)
def test_invalid_user_payload_returns_422(
    client: TestClient, db_session: Session, overrides: dict[str, Any]
) -> None:
    _, admin = seed_company(
        db_session, name="Rezona Otel", admin_email="admin@rezona.example"
    )

    with acting_as(admin):
        response = client.post("/users", json=user_payload(**overrides))

    assert response.status_code == 422


def test_duplicate_email_is_rejected_across_companies(
    client: TestClient, db_session: Session
) -> None:
    _, admin_a = seed_company(
        db_session, name="Otel A", admin_email="admin@otela.example"
    )
    _, admin_b = seed_company(
        db_session, name="Otel B", admin_email="admin@otelb.example"
    )

    with acting_as(admin_a):
        first = client.post("/users", json=user_payload(email="ortak@example.com"))
    assert first.status_code == 201

    with acting_as(admin_b):
        second = client.post("/users", json=user_payload(email="ORTAK@example.com"))
    assert second.status_code == 409


def test_company_id_in_request_body_cannot_create_user_in_another_company(
    client: TestClient, db_session: Session
) -> None:
    company_a, admin_a = seed_company(
        db_session, name="Otel A", admin_email="admin@otela.example"
    )
    company_b, _ = seed_company(
        db_session, name="Otel B", admin_email="admin@otelb.example"
    )

    with acting_as(admin_a):
        response = client.post(
            "/users",
            json=user_payload(company_id=str(company_b.id), role="operator"),
        )

    assert response.status_code == 201
    assert response.json()["company_id"] == str(company_a.id)

    saved = db_session.scalar(select(User).where(User.email == "selin@rezona.example"))
    assert saved is not None
    assert saved.company_id == company_a.id
    assert saved.company_id != company_b.id


def test_company_admin_lists_only_own_company_users(
    client: TestClient, db_session: Session
) -> None:
    seed_super_admin(db_session)
    company_a, admin_a = seed_company(
        db_session, name="Otel A", admin_email="admin@otela.example"
    )
    company_b, admin_b = seed_company(
        db_session, name="Otel B", admin_email="admin@otelb.example"
    )

    with acting_as(admin_a):
        assert client.post(
            "/users", json=user_payload(email="hr@otela.example", role="hr")
        ).status_code == 201
        assert client.post(
            "/users", json=user_payload(email="op@otela.example", role="operator")
        ).status_code == 201

    with acting_as(admin_b):
        assert client.post(
            "/users", json=user_payload(email="hr@otelb.example", role="hr")
        ).status_code == 201

    with acting_as(admin_a):
        # Attempting to filter for another company via query param must have no effect.
        response_a = client.get(f"/users?company_id={company_b.id}")
    assert response_a.status_code == 200
    users_a = response_a.json()
    assert {u["email"] for u in users_a} == {
        "admin@otela.example",
        "hr@otela.example",
        "op@otela.example",
    }
    assert all(u["company_id"] == str(company_a.id) for u in users_a)
    assert "password" not in str(users_a)

    with acting_as(admin_b):
        response_b = client.get("/users")
    assert response_b.status_code == 200
    users_b = response_b.json()
    assert {u["email"] for u in users_b} == {
        "admin@otelb.example",
        "hr@otelb.example",
    }
    assert all(u["company_id"] == str(company_b.id) for u in users_b)


def test_non_company_admin_roles_cannot_manage_company_users(
    client: TestClient, db_session: Session
) -> None:
    super_admin = seed_super_admin(db_session)
    _, admin = seed_company(
        db_session, name="Rezona Otel", admin_email="admin@rezona.example"
    )

    with acting_as(admin):
        client.post("/users", json=user_payload(email="hr@rezona.example", role="hr"))
        client.post(
            "/users", json=user_payload(email="op@rezona.example", role="operator")
        )

    hr_user = db_session.scalar(select(User).where(User.email == "hr@rezona.example"))
    op_user = db_session.scalar(select(User).where(User.email == "op@rezona.example"))
    assert hr_user is not None and op_user is not None

    for actor in (hr_user, op_user, super_admin):
        with acting_as(actor):
            assert client.get("/users").status_code == 403
            assert client.post("/users", json=user_payload(email="new@x.example")).status_code == 403


def test_inactive_company_admin_is_forbidden(
    client: TestClient, db_session: Session
) -> None:
    _, admin = seed_company(
        db_session, name="Rezona Otel", admin_email="admin@rezona.example"
    )
    admin.is_active = False
    db_session.commit()

    with acting_as(admin):
        assert client.get("/users").status_code == 403
        assert client.post("/users", json=user_payload()).status_code == 403


def test_unauthenticated_requests_return_401(client: TestClient) -> None:
    get_resp = client.get("/users")
    post_resp = client.post("/users", json=user_payload())

    assert get_resp.status_code == 401
    assert get_resp.headers.get("www-authenticate") == "Bearer"
    assert post_resp.status_code == 401
    assert post_resp.headers.get("www-authenticate") == "Bearer"
