import uuid

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.auth import require_company_admin, require_roles, require_super_admin
from app.api.deps import get_evaluation_service
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.evaluation import (
    CatalogRead,
    EvaluationRead,
    EvaluationWrite,
    HotelEndpointRead,
    HotelEndpointWrite,
)
from app.services.errors import InvalidInputError, NotFoundError
from app.services.evaluation_service import EvaluationService

router = APIRouter(tags=["evaluation"])

require_catalog_reader = require_roles(UserRole.SUPER_ADMIN, UserRole.COMPANY_ADMIN)


@router.get("/evaluation/catalog", response_model=CatalogRead)
def get_catalog(
    _: User = Depends(require_catalog_reader),
    service: EvaluationService = Depends(get_evaluation_service),
) -> CatalogRead:
    return service.catalog()


@router.get("/companies/{company_id}/hotel", response_model=HotelEndpointRead)
def get_hotel_endpoint(
    company_id: uuid.UUID,
    _: User = Depends(require_super_admin),
    service: EvaluationService = Depends(get_evaluation_service),
) -> HotelEndpointRead:
    try:
        return service.get_hotel(company_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.put("/companies/{company_id}/hotel", response_model=HotelEndpointRead)
def put_hotel_endpoint(
    company_id: uuid.UUID,
    data: HotelEndpointWrite,
    _: User = Depends(require_super_admin),
    service: EvaluationService = Depends(get_evaluation_service),
) -> HotelEndpointRead:
    try:
        return service.set_hotel(company_id, data)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/companies/me/evaluation", response_model=EvaluationRead)
def get_my_evaluation(
    actor: User = Depends(require_company_admin),
    service: EvaluationService = Depends(get_evaluation_service),
) -> EvaluationRead:
    assert actor.company_id is not None
    try:
        return service.get_evaluation(actor.company_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.put("/companies/me/evaluation", response_model=EvaluationRead)
def put_my_evaluation(
    data: EvaluationWrite,
    actor: User = Depends(require_company_admin),
    service: EvaluationService = Depends(get_evaluation_service),
) -> EvaluationRead:
    assert actor.company_id is not None
    try:
        return service.set_evaluation(actor.company_id, data)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidInputError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
