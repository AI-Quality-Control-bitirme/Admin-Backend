import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.enums import UserRole
from app.models.user import Team, User
from app.repositories.user_repository import UserRepository
from app.schemas.user import UserCreate, UserUpdate
from app.services.errors import ConflictError, ForbiddenError, NotFoundError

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
        self._check_team(actor, data.team_id)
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
            user.team_id = data.team_id
            user.is_active = data.is_active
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

    def _check_team(self, actor: User, team_id: uuid.UUID | None) -> None:
        if team_id is not None and not self._session.scalar(
            select(Team.id).where(Team.id == team_id, Team.company_id == actor.company_id)
        ):
            raise ForbiddenError("Invalid company team")

    def update_company_user(self, actor: User, user_id: uuid.UUID, data: UserUpdate) -> User:
        user = self._session.scalar(select(User).where(
            User.id == user_id, User.company_id == actor.company_id
        ))
        if not user:
            raise NotFoundError("User not found")
        if actor.role != UserRole.COMPANY_ADMIN or user.role not in ALLOWED_MANAGED_ROLES or data.role not in ALLOWED_MANAGED_ROLES:
            raise ForbiddenError("Only HR and Operator accounts can be managed")
        self._check_team(actor, data.team_id)
        if user.email != data.email or not data.is_active:
            user.reset_digest = None
            user.reset_expires_at = None
            user.session_version += 1
        user.full_name, user.email = data.full_name, data.email
        user.role, user.team_id, user.is_active = data.role, data.team_id, data.is_active
        try:
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError("This e-mail address is already in use") from exc
        self._session.refresh(user)
        return user
