"""Agronomist review queue for the treatment knowledge base (workflow 1).

Reviewers (role "agronomist" or "admin") see every sourced entry with its citations, record a decision
(verified / retired / back to pending_review) with their qualification and notes, and can approve a verified
chemical for drone spraying only with official CIB&RC / MoA&FW / DPPQS evidence. Every decision is kept as
history and audited. Admins grant or remove the agronomist role by email.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field as PydanticField
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.database import get_db
from backend.app.services.audit import write_audit
from backend.app.services.workflows import efficacy_by_condition
from backend.app.services.treatment_reviews import (
    REVIEWER_ROLES,
    ReviewError,
    record_review,
    refresh_kb,
    review_queue,
    summary,
)
from database.models import TreatmentReview, User


router = APIRouter(prefix="/treatment-reviews", tags=["Treatment review"])


class DroneApprovalIn(BaseModel):
    evidence: str = PydanticField(min_length=1, max_length=2000)
    source_url: str = PydanticField(min_length=9, max_length=2000)
    publisher_type: Literal["CIB&RC", "MoA&FW", "DPPQS"]


class ReviewIn(BaseModel):
    entry_id: str = PydanticField(min_length=3, max_length=120)
    decision: Literal["verified", "retired", "pending_review"]
    credentials: str = PydanticField(min_length=3, max_length=120)
    notes: str = PydanticField(default="", max_length=4000)
    approved_for_drone: bool = False
    drone_approval: DroneApprovalIn | None = None


class ReviewerRoleIn(BaseModel):
    email: str = PydanticField(min_length=3, max_length=320)
    grant: bool = True


def require_reviewer(user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
    profile = db.get(User, user.id)
    if profile is None or profile.role not in REVIEWER_ROLES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Agronomist or administrator access required")
    return profile


def require_admin_profile(user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
    profile = db.get(User, user.id)
    if profile is None or profile.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator access required")
    return profile


@router.get("")
def list_entries(
    status_filter: Literal["pending_review", "verified", "retired", "all"] = Query("pending_review", alias="status"),
    crop: str | None = Query(None, max_length=100),
    reviewer: User = Depends(require_reviewer),
    db: Session = Depends(get_db),
):
    everything = review_queue(db, "all")
    items = [item for item in everything
             if (status_filter == "all" or item["status"] == status_filter)
             and (not crop or item["crop"].casefold() == crop.strip().casefold())]
    return {"summary": summary(everything), "items": items, "efficacy": efficacy_by_condition(db)}


@router.get("/history/{entry_id}")
def entry_history(entry_id: str, reviewer: User = Depends(require_reviewer), db: Session = Depends(get_db)):
    rows = db.scalars(select(TreatmentReview).where(TreatmentReview.entry_id == entry_id).order_by(TreatmentReview.created_at.desc())).all()
    return [{
        "id": str(row.id), "decision": row.decision, "approved_for_drone": row.approved_for_drone,
        "drone_approval": row.drone_approval, "reviewer_name": row.reviewer_name,
        "reviewer_credentials": row.reviewer_credentials, "notes": row.notes, "created_at": row.created_at.isoformat(),
    } for row in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_review(body: ReviewIn, reviewer: User = Depends(require_reviewer), db: Session = Depends(get_db)):
    try:
        row = record_review(
            db, entry_id=body.entry_id, reviewer_id=reviewer.id, decision=body.decision,
            approved_for_drone=body.approved_for_drone,
            drone_approval=body.drone_approval.model_dump() if body.drone_approval else None,
            reviewer_name=reviewer.name or reviewer.email or "", credentials=body.credentials, notes=body.notes,
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="Treatment entry not found") from None
    except ReviewError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    db.flush()
    write_audit(db, actor_id=reviewer.id, event_type="treatment.reviewed", resource_type="treatment_entry",
                resource_id=None, details={"entry_id": body.entry_id, "decision": row.decision,
                                           "approved_for_drone": row.approved_for_drone, "review_id": str(row.id)})
    db.commit()
    refresh_kb(db)
    items = review_queue(db, "all")
    item = next((value for value in items if value["entry_id"] == body.entry_id), None)
    return {"review_id": str(row.id), "item": item, "summary": summary(items)}


@router.get("/reviewers")
def list_reviewers(admin: User = Depends(require_admin_profile), db: Session = Depends(get_db)):
    users = db.scalars(select(User).where(User.role.in_(REVIEWER_ROLES)).order_by(User.role, User.email)).all()
    counts = dict(db.execute(select(TreatmentReview.reviewer_id, func.count()).group_by(TreatmentReview.reviewer_id)).all())
    return [{"id": str(user.id), "email": user.email, "name": user.name, "role": user.role, "reviews": counts.get(user.id, 0)} for user in users]


@router.post("/reviewers")
def set_reviewer(body: ReviewerRoleIn, admin: User = Depends(require_admin_profile), db: Session = Depends(get_db)):
    email = body.email.strip().casefold()
    target = db.scalar(select(User).where(func.lower(User.email) == email))
    if target is None:
        raise HTTPException(status_code=404, detail="No user with that email has signed in yet")
    if target.role == "admin":
        raise HTTPException(status_code=409, detail="Administrators can already review; their role is not changed here")
    if body.grant and target.role not in ("farmer", "agronomist"):
        raise HTTPException(status_code=409, detail=f"This user has the '{target.role}' role; change it manually if intended")
    new_role = "agronomist" if body.grant else "farmer"
    if not body.grant and target.role != "agronomist":
        raise HTTPException(status_code=409, detail="This user is not an agronomist")
    previous = target.role
    target.role = new_role
    target.updated_at = datetime.now(timezone.utc)
    write_audit(db, actor_id=admin.id, event_type="user.role_changed", resource_type="user", resource_id=target.id,
                details={"from": previous, "to": new_role})
    db.commit()
    return {"id": str(target.id), "email": target.email, "role": target.role}
