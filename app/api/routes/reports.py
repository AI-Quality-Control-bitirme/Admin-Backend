"""Reporting reads approved snapshots only, never the mutable evaluation draft."""

import math
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import require_roles
from app.db.session import get_db
from app.models.call_upload import CallUpload, PublishedCard, draft_version
from app.models.enums import UserRole
from app.models.user import Team, User
from app.schemas.call import EvaluationPhase

router = APIRouter(tags=["published scorecards"])
operator = require_roles(UserRole.OPERATOR)
leader = require_roles(UserRole.HR)
# HR is the quality analyst, who accepts and publishes a review (SoW UC10).
publisher = require_roles(UserRole.COMPANY_ADMIN, UserRole.HR)


@router.post("/calls/{call_id}/evaluation/publish", status_code=201)
def publish(
    call_id: uuid.UUID, version: str, confirm_review: bool = False,
    actor: User = Depends(publisher), db: Session = Depends(get_db),
):
    call = db.scalar(select(CallUpload).where(
        CallUpload.call_id == call_id, CallUpload.company_id == actor.company_id
    ).with_for_update())
    if not call:
        raise HTTPException(404, "Call not found")
    draft = call.evaluation_draft or {}
    score = draft.get("overall_score")
    if (not call.representative_id or call.evaluation_phase != EvaluationPhase.COMPLETE.value
            or type(score) not in (int, float) or not math.isfinite(score)):
        raise HTTPException(409, "A completed, scored call with a representative is required")
    if version != draft_version(draft):
        raise HTTPException(409, "Draft changed. Reload and review the latest evaluation.")
    if draft.get("review_required") and not confirm_review:
        raise HTTPException(409, "This scorecard needs a review. Confirm the review to publish it.")
    published = db.get(PublishedCard, call_id)
    if published and draft_version(published.card) == version:
        raise HTTPException(409, "Already published")
    # One row per call: a correction replaces the card, so reports count the call once.
    published = published or PublishedCard(call_id=call_id)
    published.approved_by = actor.id
    published.published_at = datetime.now(timezone.utc)
    published.card = draft
    published.version_number = call.current_version
    db.add(published)
    db.commit()
    return {"call_id": call_id, "published": True}


def approved(actor: User):
    return select(CallUpload, PublishedCard).join(
        PublishedCard, PublishedCard.call_id == CallUpload.call_id
    ).where(CallUpload.company_id == actor.company_id).order_by(PublishedCard.published_at.desc())


def summary(call: CallUpload, publication: PublishedCard) -> dict:
    return {
        "call_id": call.call_id,
        "file_name": call.original_filename,
        "representative_name": call.representative_name,
        "published_at": publication.published_at,
        "score": publication.card["overall_score"],
    }


@router.get("/me/scorecards")
def my_cards(actor: User = Depends(operator), db: Session = Depends(get_db)) -> list[dict]:
    query = approved(actor).where(CallUpload.representative_id == actor.id)
    return [summary(call, card) for call, card in db.execute(query)]


@router.get("/me/scorecards/{call_id}")
def my_card(call_id: uuid.UUID, actor: User = Depends(operator), db: Session = Depends(get_db)) -> dict:
    row = db.execute(approved(actor).where(
        CallUpload.representative_id == actor.id, CallUpload.call_id == call_id
    )).first()
    if not row:
        raise HTTPException(404, "Published card not found")
    # Prompts and raw AI answers are for the super admin only.
    return {key: value for key, value in row[1].card.items() if key != "agent_traces"}


@router.get("/teams/{team_id}/report")
def team_report(team_id: uuid.UUID, actor: User = Depends(leader), db: Session = Depends(get_db)) -> dict:
    if actor.team_id != team_id or not db.scalar(select(Team.id).where(
        Team.id == team_id, Team.company_id == actor.company_id
    )):
        raise HTTPException(403, "Not your team")
    query = approved(actor).join(User, User.id == CallUpload.representative_id).where(
        User.company_id == actor.company_id, User.team_id == team_id, User.role == UserRole.OPERATOR
    )
    calls = [summary(call, card) for call, card in db.execute(query)]
    average = sum(row["score"] for row in calls) / len(calls) if calls else None
    return {"average_score": average, "calls": calls}
