import uuid

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.auth import require_super_admin
from app.api.deps import get_company_service, get_registration_service
from app.models.user import User
from app.schemas.company import (
    CompanyDetailRead,
    CompanyRead,
    CompanyRegister,
    CompanyRegistrationRead,
    CompanySummaryRead,
)
from app.schemas.user import UserRead
from app.services.company_service import CompanyService
from app.services.errors import ConflictError, ForbiddenError, NotFoundError
from app.services.registration_service import RegistrationService

router = APIRouter(prefix="/companies", tags=["companies"])


@router.post(
    "/register",
    response_model=CompanyRegistrationRead,
    status_code=status.HTTP_201_CREATED,
)
def register_company(
    data: CompanyRegister,
    service: RegistrationService = Depends(get_registration_service),
) -> CompanyRegistrationRead:
    try:
        company, admin = service.register_company(data)
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return CompanyRegistrationRead(
        company=CompanyRead.model_validate(company),
        admin=UserRead.model_validate(admin),
    )


@router.get(
    "",
    response_model=list[CompanySummaryRead],
)
def list_companies(
    actor: User = Depends(require_super_admin),
    service: CompanyService = Depends(get_company_service),
) -> list[CompanySummaryRead]:
    try:
        return service.list_companies(actor=actor)
    except ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get(
    "/{company_id}",
    response_model=CompanyDetailRead,
)
def get_company(
    company_id: uuid.UUID,
    actor: User = Depends(require_super_admin),
    service: CompanyService = Depends(get_company_service),
) -> CompanyDetailRead:
    try:
        return service.get_company_detail(actor=actor, company_id=company_id)
    except ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
