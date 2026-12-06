from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.database import get_db
from backend.app.schemas.outcome import OutcomeCreate, OutcomeResponse
from backend.app.services.audit import write_audit
from database.models import FarmAction, FarmOutcome


router = APIRouter(prefix="/outcomes", tags=["Outcomes"])


@router.get("", response_model=list[OutcomeResponse])
def list_outcomes(user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return db.scalars(select(FarmOutcome).where(FarmOutcome.owner_id == user.id).order_by(FarmOutcome.outcome_date.desc())).all()


@router.post("", response_model=OutcomeResponse, status_code=status.HTTP_201_CREATED)
def create_outcome(payload: OutcomeCreate, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    action = db.scalar(select(FarmAction).where(FarmAction.id == payload.action_id, FarmAction.owner_id == user.id))
    if action is None:
        raise HTTPException(status_code=404, detail="Action not found")
    if db.scalar(select(FarmOutcome.id).where(FarmOutcome.action_id == action.id)):
        raise HTTPException(status_code=409, detail="An outcome has already been recorded for this action")
    outcome = FarmOutcome(owner_id=user.id, action_id=action.id, outcome_date=payload.outcome_date, outcome=payload.outcome.strip(), notes=payload.notes, created_at=datetime.now(timezone.utc))
    if not outcome.outcome:
        raise HTTPException(status_code=422, detail="Outcome cannot be blank")
    db.add(outcome)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="An outcome has already been recorded for this action") from exc
    db.refresh(outcome)
    write_audit(db, actor_id=user.id, event_type="outcome.recorded", resource_type="farm_outcome", resource_id=outcome.id, details={"action_id": str(action.id)})
    db.commit()
    return outcome
