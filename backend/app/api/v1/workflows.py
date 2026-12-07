"""Farmer workflows: treatment follow-ups and nearby outbreak alerts (see services/workflows.py)."""
from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field as PydanticField
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.database import get_db
from backend.app.services import workflows
from backend.app.services.audit import write_audit
from database.models import AnalysisFollowup


router = APIRouter(tags=["Workflows"])


class FollowupUpdate(BaseModel):
    outcome: Literal["improved", "no_change", "worse", "not_treated"] | None = None
    notes: str | None = PydanticField(default=None, max_length=2000)
    followup_analysis_id: UUID | None = None
    dismiss: bool = False


@router.get("/followups")
def get_followups(user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    result = workflows.list_followups(db, user.id)
    db.commit()  # keeps rows created for newly diagnosed analyses
    return result


@router.patch("/followups/{followup_id}")
def update_followup(followup_id: UUID, body: FollowupUpdate, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    row = db.scalar(select(AnalysisFollowup).where(AnalysisFollowup.id == followup_id, AnalysisFollowup.owner_id == user.id))
    if row is None:
        raise HTTPException(status_code=404, detail="Follow-up not found")
    if row.status != "due":
        raise HTTPException(status_code=409, detail="This follow-up has already been recorded")
    try:
        workflows.complete_followup(db, row, outcome=body.outcome, notes=body.notes, followup_analysis_id=body.followup_analysis_id, dismiss=body.dismiss)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    write_audit(db, actor_id=user.id, event_type="followup.recorded", resource_type="analysis_followup", resource_id=row.id,
                details={"status": row.status, "outcome": row.outcome})
    db.commit()
    return {"id": str(row.id), "status": row.status, "outcome": row.outcome}


@router.get("/outbreaks")
def get_outbreaks(user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return workflows.outbreaks_for_owner(db, user.id)
