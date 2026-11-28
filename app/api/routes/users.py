from fastapi import APIRouter, Depends, HTTPException, status

from app.api.auth import require_company_admin
from app.api.deps import get_user_service
from app.models.user import User
from app.schemas.user import UserCreate, UserRead
from app.services.errors import ConflictError, ForbiddenError
from app.services.user_service import UserService

router = APIRouter(prefix="/users", tags=["users"])


@router.post(
    "",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
)
def create_user(
    data: UserCreate,
    actor: User = Depends(require_company_admin),
    service: UserService = Depends(get_user_service),
) -> UserRead:
    try:
        user = service.create_company_user(actor=actor, data=data)
    except ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return UserRead.model_validate(user)


@router.get(
    "",
    response_model=list[UserRead],
)
def list_users(
    actor: User = Depends(require_company_admin),
    service: UserService = Depends(get_user_service),
) -> list[UserRead]:
    try:
        users = service.list_company_users(actor=actor)
    except ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return [UserRead.model_validate(user) for user in users]
