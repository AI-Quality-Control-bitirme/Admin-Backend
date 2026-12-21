from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.auth import require_company_admin, require_roles
from app.db.session import get_db
from app.models.enums import UserRole
from app.models.user import Team, User
from app.schemas.user import RepresentativeRead, TeamCreate, TeamRead

router = APIRouter(tags=["teams"])
manager = require_roles(UserRole.COMPANY_ADMIN, UserRole.HR)


@router.get("/representatives", response_model=list[RepresentativeRead])
def representatives(actor: User = Depends(manager), db: Session = Depends(get_db)):
    return db.scalars(select(User).where(
        User.company_id == actor.company_id,
        User.role == UserRole.OPERATOR,
        User.is_active.is_(True),
    ).order_by(User.full_name, User.id)).all()


@router.get("/teams", response_model=list[TeamRead])
def teams(actor: User = Depends(require_roles(UserRole.COMPANY_ADMIN, UserRole.HR, UserRole.OPERATOR)), db: Session = Depends(get_db)):
    query = select(Team).where(Team.company_id == actor.company_id)
    if actor.role != UserRole.COMPANY_ADMIN:
        query = query.where(Team.id == actor.team_id)
    return db.scalars(query.order_by(Team.name)).all()


@router.post("/teams", response_model=TeamRead, status_code=201)
def create_team(data: TeamCreate, actor: User = Depends(require_company_admin), db: Session = Depends(get_db)):
    team = Team(company_id=actor.company_id, name=data.name)
    db.add(team)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Team name already in use") from exc
    db.refresh(team)
    return team
