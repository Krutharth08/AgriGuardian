from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.core.ownership import get_owned_field_or_404
from backend.app.database import get_db
from backend.app.schemas.action import ActionCreate, ActionResponse, ActionUpdate
from backend.app.services.audit import write_audit
from database.models import CropCycle, FarmAction


router = APIRouter(prefix="/actions", tags=["Actions"])
CHEMICAL_TERMS = ("chemical", "pesticide", "insecticide", "fungicide", "herbicide", "spray", "treatment")
CHEMICAL_SAFETY_NOTE = (
    "Chemical use can harm people, animals, beneficial insects, and crops. Follow the locally approved product label, "
    "wear required protective equipment, observe re-entry and pre-harvest intervals, and consult a qualified agronomist."
)


def _validate_context(field_id: UUID | None, crop_cycle_id: UUID | None, owner_id: UUID, db: Session) -> None:
    if crop_cycle_id is None:
        if field_id is not None:
            get_owned_field_or_404(field_id, owner_id, db)
        return
    cycle = db.get(CropCycle, crop_cycle_id)
    if cycle is None:
        raise HTTPException(status_code=404, detail="Crop cycle not found")
    get_owned_field_or_404(cycle.field_id, owner_id, db)
    if field_id is not None and field_id != cycle.field_id:
        raise HTTPException(status_code=422, detail="Crop cycle does not belong to the selected field")


def _safety_note(action_type: str) -> str | None:
    value = action_type.casefold()
    return CHEMICAL_SAFETY_NOTE if any(term in value for term in CHEMICAL_TERMS) else None


@router.get("", response_model=list[ActionResponse])
def list_actions(user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return db.scalars(select(FarmAction).where(FarmAction.owner_id == user.id).order_by(FarmAction.action_date.desc(), FarmAction.created_at.desc())).all()


@router.post("", response_model=ActionResponse, status_code=status.HTTP_201_CREATED)
def create_action(payload: ActionCreate, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    _validate_context(payload.field_id, payload.crop_cycle_id, user.id, db)
    cycle = db.get(CropCycle, payload.crop_cycle_id) if payload.crop_cycle_id else None
    now = datetime.now(timezone.utc)
    action = FarmAction(
        owner_id=user.id,
        field_id=cycle.field_id if cycle else payload.field_id,
        crop_cycle_id=payload.crop_cycle_id,
        action_type=payload.action_type.strip(),
        description=payload.description.strip(),
        action_date=payload.action_date,
        responsible_person=payload.responsible_person.strip() if payload.responsible_person else None,
        status=payload.status,
        notes=payload.notes,
        safety_note=_safety_note(payload.action_type),
        created_at=now,
        updated_at=now,
    )
    db.add(action)
    db.commit()
    db.refresh(action)
    write_audit(db, actor_id=user.id, event_type="action.created", resource_type="farm_action", resource_id=action.id, details={"action_type": action.action_type, "status": action.status})
    db.commit()
    return action


@router.patch("/{action_id}", response_model=ActionResponse)
def update_action(action_id: UUID, payload: ActionUpdate, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    action = db.scalar(select(FarmAction).where(FarmAction.id == action_id, FarmAction.owner_id == user.id))
    if action is None:
        raise HTTPException(status_code=404, detail="Action not found")
    values = payload.model_dump(exclude_unset=True)
    if "action_type" in values:
        values["action_type"] = values["action_type"].strip()
        if not values["action_type"]:
            raise HTTPException(status_code=422, detail="Action type cannot be blank")
        action.safety_note = _safety_note(values["action_type"])
    if "description" in values:
        values["description"] = values["description"].strip()
        if not values["description"]:
            raise HTTPException(status_code=422, detail="Description cannot be blank")
    for key, value in values.items():
        setattr(action, key, value)
    action.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(action)
    write_audit(db, actor_id=user.id, event_type="action.updated", resource_type="farm_action", resource_id=action.id, details={"status": action.status})
    db.commit()
    return action
