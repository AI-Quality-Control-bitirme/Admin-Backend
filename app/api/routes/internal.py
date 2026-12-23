"""Service-to-service endpoints. Not for the panel: a user's sign-in does not open them."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.auth import require_service_token
from app.api.deps import get_evaluation_config_service
from app.services.errors import NotFoundError
from app.services.evaluation_config_service import EvaluationConfigService

router = APIRouter(prefix="/internal", tags=["internal"], dependencies=[Depends(require_service_token)])


@router.get("/companies/{company_id}/evaluation-config")
def get_evaluation_config(
    company_id: uuid.UUID,
    service: EvaluationConfigService = Depends(get_evaluation_config_service),
) -> dict[str, Any]:
    """Merged agent settings of one company, for the AI Evaluation Service."""
    try:
        return service.for_company(company_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
