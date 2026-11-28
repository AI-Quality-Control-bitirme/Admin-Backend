import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models.company import Company


class CompanyRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def name_exists(self, name: str) -> bool:
        stmt = select(Company.id).where(func.lower(Company.name) == name.lower())
        return self._session.scalar(stmt) is not None

    def add(self, name: str) -> Company:
        company = Company(name=name)
        self._session.add(company)
        self._session.flush()
        return company

    def list_all_with_users(self) -> list[Company]:
        stmt = (
            select(Company)
            .options(selectinload(Company.users))
            .order_by(Company.created_at.desc(), Company.name.asc())
        )
        return list(self._session.scalars(stmt).all())

    def get_by_id_with_users(self, company_id: uuid.UUID) -> Company | None:
        stmt = (
            select(Company)
            .options(selectinload(Company.users))
            .where(Company.id == company_id)
        )
        return self._session.scalar(stmt)
