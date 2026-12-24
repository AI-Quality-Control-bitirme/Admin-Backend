"""Super-admin screens for AIP evaluations across every company."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.auth import require_super_admin
from app.db.session import get_db
from app.models.user import User
from app.services.errors import NotFoundError
from app.services.ops_service import OpsService

router = APIRouter(prefix="/super-admin/evaluations", tags=["super-admin"])


def get_ops_service(session: Session = Depends(get_db)) -> OpsService:
    return OpsService(session)


@router.get("")
def list_evaluations(
    _: User = Depends(require_super_admin),
    service: OpsService = Depends(get_ops_service),
) -> list[dict]:
    return service.list_evaluations()


@router.get("/{call_id}")
def get_evaluation(
    call_id: uuid.UUID,
    _: User = Depends(require_super_admin),
    service: OpsService = Depends(get_ops_service),
) -> dict:
    try:
        return service.get_evaluation(call_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
