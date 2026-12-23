from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.auth import get_current_active_user
from app.core.config import Settings, get_settings
from app.core.security import create_access_token, verify_password
from app.db.session import get_db
from app.models.user import User
from app.repositories.user_repository import UserRepository
from app.schemas.auth import ForgotPassword, LoginRequest, LoginResponse, ResetPassword, SessionRead
from app.schemas.user import UserRead
from app.services.password_reset import consume_link, request_link


router = APIRouter(prefix="/auth", tags=["authentication"])


@router.post("/login", response_model=LoginResponse)
def login(
    data: LoginRequest,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LoginResponse:
    user = UserRepository(session).get_by_email(data.email)
    if user is None or not verify_password(data.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid e-mail or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive",
        )

    token = create_access_token(
        user_id=user.id,
        role=user.role.value,
        company_id=user.company_id,
        secret=settings.jwt_secret,
        issuer=settings.jwt_issuer,
        ttl_seconds=settings.jwt_ttl_seconds,
        session_version=user.session_version,
    )
    return LoginResponse(
        access_token=token,
        expires_in=settings.jwt_ttl_seconds,
        user=UserRead.model_validate(user),
        company_name=user.company.name if user.company else None,
    )


@router.get("/session")
def current_session(user: User = Depends(get_current_active_user)) -> SessionRead:
    return SessionRead(user=UserRead.model_validate(user), company_name=user.company.name if user.company else None)


@router.post("/forgot-password", status_code=202)
def forgot_password(
    data: ForgotPassword,
    tasks: BackgroundTasks,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    # Even the lookup runs after the identical response has been sent.
    tasks.add_task(request_link, session.get_bind(), data.email, settings)
    return {"message": "If the account exists, a reset link will be sent."}


@router.post("/reset-password")
def reset_password(data: ResetPassword, session: Session = Depends(get_db)) -> dict[str, bool]:
    if not consume_link(session, data.token, data.new_password):
        raise HTTPException(400, "Bağlantı geçersiz veya süresi dolmuş. Yeni bağlantı isteyin.")
    return {"reset": True}
