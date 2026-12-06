"""GET /crop-cycles/{crop_cycle_id}/estimate (docs/farm_planning/SPEC.md sections 3-4). Owner only."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.database import get_db
from backend.app.services.estimates import build_estimate
from database.models import CropCycle, Farm, Field


router = APIRouter(prefix="/crop-cycles", tags=["Estimates"])


@router.get("/{crop_cycle_id}/estimate")
def crop_cycle_estimate(crop_cycle_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    row = db.execute(
        select(CropCycle, Field, Farm)
        .join(Field, Field.id == CropCycle.field_id)
        .join(Farm, Farm.id == Field.farm_id)
        .where(CropCycle.id == crop_cycle_id, Farm.owner_id == user.id)
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Crop cycle not found")
    cycle, field, farm = row
    return build_estimate(db, cycle, field, farm, user.id)
