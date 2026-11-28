import uuid

from sqlalchemy.orm import Session

from app.models.company import Company
from app.models.enums import UserRole
from app.models.user import User
from app.repositories.company_repository import CompanyRepository
from app.schemas.company import CompanyDetailRead, CompanySummaryRead
from app.schemas.user import UserRead
from app.services.errors import ForbiddenError, NotFoundError


def _sorted_users(company: Company) -> list[User]:
    return sorted(company.users, key=lambda u: (u.created_at, u.email))


def _primary_admin(users: list[User]) -> UserRead | None:
    for user in users:
        if user.role is UserRole.COMPANY_ADMIN:
            return UserRead.model_validate(user)
    return None


class CompanyService:
    def __init__(self, session: Session) -> None:
        self._companies = CompanyRepository(session)

    def list_companies(self, *, actor: User) -> list[CompanySummaryRead]:
        if actor.role is not UserRole.SUPER_ADMIN:
            raise ForbiddenError("Only Super Admin can list companies")

        result: list[CompanySummaryRead] = []
        for company in self._companies.list_all_with_users():
            users = _sorted_users(company)
            result.append(
                CompanySummaryRead(
                    id=company.id,
                    name=company.name,
                    created_at=company.created_at,
                    admin=_primary_admin(users),
                    user_count=len(users),
                )
            )
        return result

    def get_company_detail(self, *, actor: User, company_id: uuid.UUID) -> CompanyDetailRead:
        if actor.role is not UserRole.SUPER_ADMIN:
            raise ForbiddenError("Only Super Admin can view company details")

        company = self._companies.get_by_id_with_users(company_id)
        if company is None:
            raise NotFoundError("Company not found")

        users = _sorted_users(company)
        return CompanyDetailRead(
            id=company.id,
            name=company.name,
            created_at=company.created_at,
            updated_at=company.updated_at,
            admin=_primary_admin(users),
            user_count=len(users),
            users=[UserRead.model_validate(user) for user in users],
        )
