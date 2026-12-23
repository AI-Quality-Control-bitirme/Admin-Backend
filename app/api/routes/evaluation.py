from fastapi import APIRouter, Depends, HTTPException, status

from app.api.auth import require_company_admin, require_roles, require_super_admin
from app.api.deps import get_agent_catalog_service, get_evaluation_service
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.evaluation import (
    CatalogRead,
    EvaluationRead,
    EvaluationWrite,
    SharedAgentRead,
    SharedAgentWrite,
)
from app.services.agent_catalog_service import AgentCatalogService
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


@router.get("/evaluation/agents", response_model=list[SharedAgentRead])
def list_shared_agents(
    _: User = Depends(require_super_admin),
    service: AgentCatalogService = Depends(get_agent_catalog_service),
) -> list[SharedAgentRead]:
    return service.list_agents()


@router.put("/evaluation/agents/{key}", response_model=SharedAgentRead)
def put_shared_agent(
    key: str,
    data: SharedAgentWrite,
    actor: User = Depends(require_super_admin),
    service: AgentCatalogService = Depends(get_agent_catalog_service),
) -> SharedAgentRead:
    """Change an agent for every company that uses it."""
    try:
        return service.update_agent(key, data, actor)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidInputError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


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
