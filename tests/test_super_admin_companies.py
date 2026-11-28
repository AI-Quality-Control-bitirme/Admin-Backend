import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import User
from tests.test_company_users import (
    acting_as,
    seed_company,
    seed_super_admin,
    user_payload,
)


def test_super_admin_can_list_and_inspect_companies(
    client: TestClient, db_session: Session
) -> None:
    super_admin = seed_super_admin(db_session)
    company_a, admin_a = seed_company(
        db_session,
        name="Rezona Otel",
        admin_email="ayse@rezona.example",
        admin_name="Ayşe Yılmaz",
    )
    company_b, _ = seed_company(
        db_session,
        name="Ege Resort",
        admin_email="mehmet@ege.example",
        admin_name="Mehmet Kaya",
    )

    with acting_as(admin_a):
        assert client.post(
            "/users", json=user_payload(email="hr@rezona.example", role="hr")
        ).status_code == 201

    with acting_as(super_admin):
        list_resp = client.get("/companies")
        detail_resp = client.get(f"/companies/{company_a.id}")
        missing_resp = client.get(f"/companies/{uuid.uuid4()}")

    assert list_resp.status_code == 200
    companies = {item["name"]: item for item in list_resp.json()}
    assert set(companies) == {"Rezona Otel", "Ege Resort"}
    assert companies["Rezona Otel"]["user_count"] == 2
    assert companies["Rezona Otel"]["admin"]["email"] == "ayse@rezona.example"
    assert companies["Rezona Otel"]["admin"]["full_name"] == "Ayşe Yılmaz"
    assert companies["Ege Resort"]["user_count"] == 1
    assert companies["Ege Resort"]["id"] == str(company_b.id)
    assert "password" not in str(list_resp.json())

    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["id"] == str(company_a.id)
    assert detail["name"] == "Rezona Otel"
    assert detail["admin"]["email"] == "ayse@rezona.example"
    assert {u["email"] for u in detail["users"]} == {
        "ayse@rezona.example",
        "hr@rezona.example",
    }
    assert "password" not in str(detail)

    assert missing_resp.status_code == 404


def test_non_super_admin_roles_cannot_access_super_admin_company_endpoints(
    client: TestClient, db_session: Session
) -> None:
    company, admin = seed_company(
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

    for actor in (admin, hr_user, op_user):
        with acting_as(actor):
            assert client.get("/companies").status_code == 403
            assert client.get(f"/companies/{company.id}").status_code == 403


def test_inactive_super_admin_is_forbidden(
    client: TestClient, db_session: Session
) -> None:
    super_admin = seed_super_admin(db_session)
    company, _ = seed_company(
        db_session, name="Rezona Otel", admin_email="admin@rezona.example"
    )
    super_admin.is_active = False
    db_session.commit()

    with acting_as(super_admin):
        assert client.get("/companies").status_code == 403
        assert client.get(f"/companies/{company.id}").status_code == 403


def test_unauthenticated_super_admin_endpoints_return_401(
    client: TestClient, db_session: Session
) -> None:
    company, _ = seed_company(
        db_session, name="Rezona Otel", admin_email="admin@rezona.example"
    )

    list_resp = client.get("/companies")
    detail_resp = client.get(f"/companies/{company.id}")

    assert list_resp.status_code == 401
    assert list_resp.headers.get("www-authenticate") == "Bearer"
    assert detail_resp.status_code == 401
    assert detail_resp.headers.get("www-authenticate") == "Bearer"
