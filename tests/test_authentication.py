from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Company, UserRole
from app.repositories.user_repository import UserRepository


PASSWORD = "guclu-parola-1"


def create_role_accounts(db_session: Session) -> dict[UserRole, str]:
    company = Company(name="Login Oteli")
    db_session.add(company)
    db_session.flush()
    repository = UserRepository(db_session)
    emails: dict[UserRole, str] = {}
    for role in UserRole:
        email = f"{role.value}@login.example"
        repository.add(
            email=email,
            full_name=role.value.replace("_", " ").title(),
            password=PASSWORD,
            role=role,
            company_id=None if role is UserRole.SUPER_ADMIN else company.id,
        )
        emails[role] = email
    db_session.commit()
    return emails


def login(client: TestClient, email: str, password: str = PASSWORD) -> Any:
    return client.post("/auth/login", json={"email": email, "password": password})


def test_registered_company_admin_can_log_in(client: TestClient) -> None:
    registration = {
        "company_name": "Yeni Otel",
        "admin_full_name": "Nurettin Demirel",
        "admin_email": "nurettin@yeniotel.example",
        "admin_password": PASSWORD,
    }
    assert client.post("/companies/register", json=registration).status_code == 201

    response = login(client, registration["admin_email"])

    assert response.status_code == 200
    assert response.json()["user"]["role"] == "company_admin"
    assert response.json()["company_name"] == "Yeni Otel"


def test_all_four_roles_can_log_in_and_use_their_permissions(
    client: TestClient,
    db_session: Session,
) -> None:
    emails = create_role_accounts(db_session)

    tokens: dict[UserRole, str] = {}
    for role, email in emails.items():
        response = login(client, email)
        assert response.status_code == 200
        body = response.json()
        assert body["token_type"] == "bearer"
        assert body["user"]["role"] == role.value
        tokens[role] = body["access_token"]

    super_admin_response = client.get(
        "/companies",
        headers={"Authorization": f"Bearer {tokens[UserRole.SUPER_ADMIN]}"},
    )
    assert super_admin_response.status_code == 200

    company_admin_response = client.get(
        "/users",
        headers={"Authorization": f"Bearer {tokens[UserRole.COMPANY_ADMIN]}"},
    )
    assert company_admin_response.status_code == 200

    for role in (UserRole.HR, UserRole.OPERATOR):
        forbidden = client.get(
            "/users",
            headers={"Authorization": f"Bearer {tokens[role]}"},
        )
        assert forbidden.status_code == 403


def test_invalid_credentials_and_tampered_token_are_rejected(
    client: TestClient,
    db_session: Session,
) -> None:
    email = create_role_accounts(db_session)[UserRole.SUPER_ADMIN]

    assert login(client, email, "yanlis-parola").status_code == 401
    token = login(client, email).json()["access_token"]
    response = client.get(
        "/companies",
        headers={"Authorization": f"Bearer {token[:-1]}x"},
    )
    assert response.status_code == 401


def test_inactive_user_cannot_log_in(client: TestClient, db_session: Session) -> None:
    email = create_role_accounts(db_session)[UserRole.OPERATOR]
    user = UserRepository(db_session).get_by_email(email)
    assert user is not None
    user.is_active = False
    db_session.commit()

    assert login(client, email).status_code == 403
