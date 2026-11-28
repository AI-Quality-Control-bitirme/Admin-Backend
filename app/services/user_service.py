from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.enums import UserRole
from app.models.user import User
from app.repositories.user_repository import UserRepository
from app.schemas.user import UserCreate
from app.services.errors import ConflictError, ForbiddenError

ALLOWED_MANAGED_ROLES = frozenset({UserRole.HR, UserRole.OPERATOR})


class UserService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._users = UserRepository(session)

    def create_company_user(self, *, actor: User, data: UserCreate) -> User:
        if actor.role is not UserRole.COMPANY_ADMIN or actor.company_id is None:
            raise ForbiddenError("Only a Company Admin can create company users")
        if data.role not in ALLOWED_MANAGED_ROLES:
            raise ForbiddenError("Company Admins can only create HR or Operator accounts")
        if self._users.email_exists(data.email):
            raise ConflictError("This e-mail address is already in use")

        try:
            user = self._users.add(
                email=data.email,
                full_name=data.full_name,
                password=data.password,
                role=data.role,
                company_id=actor.company_id,
            )
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError("This e-mail address is already in use") from exc

        self._session.refresh(user)
        return user

    def list_company_users(self, *, actor: User) -> list[User]:
        if actor.role is not UserRole.COMPANY_ADMIN or actor.company_id is None:
            raise ForbiddenError("Only a Company Admin can list company users")
        return self._users.list_by_company(actor.company_id)
