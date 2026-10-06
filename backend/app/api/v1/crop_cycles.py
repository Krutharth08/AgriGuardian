from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.schemas.crop_cycle import (
    CropCycleCreate,
    CropCycleResponse,
    CropCycleUpdate,
)
from database.models import CropCycle, Field


router = APIRouter(
    prefix="/fields/{field_id}/crop-cycles",
    tags=["Crop Cycles"],
)


@router.post(
    "",
    response_model=CropCycleResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_crop_cycle(
    field_id: UUID,
    crop_data: CropCycleCreate,
    db: Session = Depends(get_db),
):
    field = db.get(Field, field_id)

    if field is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Field not found",
        )

    crop_cycle = CropCycle(
        field_id=field_id,
        crop_name=crop_data.crop_name,
        variety=crop_data.variety,
        season=crop_data.season,
        sowing_date=crop_data.sowing_date,
        expected_harvest_date=crop_data.expected_harvest_date,
        actual_harvest_date=crop_data.actual_harvest_date,
        status=crop_data.status,
    )

    db.add(crop_cycle)
    db.commit()
    db.refresh(crop_cycle)

    return crop_cycle


@router.get(
    "",
    response_model=list[CropCycleResponse],
)
def get_crop_cycles(
    field_id: UUID,
    db: Session = Depends(get_db),
):
    field = db.get(Field, field_id)

    if field is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Field not found",
        )

    statement = (
        select(CropCycle)
        .where(CropCycle.field_id == field_id)
        .order_by(CropCycle.created_at.desc())
    )

    return db.scalars(statement).all()


@router.get(
    "/{crop_cycle_id}",
    response_model=CropCycleResponse,
)
def get_crop_cycle(
    field_id: UUID,
    crop_cycle_id: UUID,
    db: Session = Depends(get_db),
):
    crop_cycle = db.get(CropCycle, crop_cycle_id)

    if crop_cycle is None or crop_cycle.field_id != field_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Crop cycle not found",
        )

    return crop_cycle


@router.patch(
    "/{crop_cycle_id}",
    response_model=CropCycleResponse,
)
def update_crop_cycle(
    field_id: UUID,
    crop_cycle_id: UUID,
    crop_data: CropCycleUpdate,
    db: Session = Depends(get_db),
):
    crop_cycle = db.get(CropCycle, crop_cycle_id)

    if crop_cycle is None or crop_cycle.field_id != field_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Crop cycle not found",
        )

    update_data = crop_data.model_dump(
        exclude_unset=True,
    )

    for field, value in update_data.items():
        setattr(crop_cycle, field, value)

    db.commit()
    db.refresh(crop_cycle)

    return crop_cycle


@router.delete(
    "/{crop_cycle_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_crop_cycle(
    field_id: UUID,
    crop_cycle_id: UUID,
    db: Session = Depends(get_db),
):
    crop_cycle = db.get(CropCycle, crop_cycle_id)

    if crop_cycle is None or crop_cycle.field_id != field_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Crop cycle not found",
        )

    db.delete(crop_cycle)
    db.commit()

    return None