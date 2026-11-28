from fastapi import Depends
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services.company_service import CompanyService
from app.services.registration_service import RegistrationService
from app.services.user_service import UserService


def get_registration_service(
    session: Session = Depends(get_db),
) -> RegistrationService:
    return RegistrationService(session)


def get_user_service(
    session: Session = Depends(get_db),
) -> UserService:
    return UserService(session)


def get_company_service(
    session: Session = Depends(get_db),
) -> CompanyService:
    return CompanyService(session)
