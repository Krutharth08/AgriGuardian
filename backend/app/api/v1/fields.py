from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.schemas.field import FieldCreate, FieldResponse, FieldUpdate
from database.models import Farm, Field


router = APIRouter(
    prefix="/fields",
    tags=["Fields"],
)

farms_router = APIRouter(
    prefix="/farms",
    tags=["Fields"],
)


def _get_farm_or_404(farm_id: UUID, db: Session) -> Farm:
    farm = db.get(Farm, farm_id)

    if farm is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Farm not found",
        )

    return farm


def _get_field_or_404(field_id: UUID, db: Session) -> Field:
    field = db.get(Field, field_id)

    if field is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Field not found",
        )

    return field


@router.post(
    "",
    response_model=FieldResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_field(
    field_data: FieldCreate,
    db: Session = Depends(get_db),
):
    _get_farm_or_404(field_data.farm_id, db)

    field = Field(**field_data.model_dump())
    db.add(field)
    db.commit()
    db.refresh(field)

    return field


@farms_router.get(
    "/{farm_id}/fields",
    response_model=list[FieldResponse],
)
def get_fields_for_farm(
    farm_id: UUID,
    db: Session = Depends(get_db),
):
    _get_farm_or_404(farm_id, db)

    statement = (
        select(Field)
        .where(Field.farm_id == farm_id)
        .order_by(Field.created_at.desc())
    )

    return db.scalars(statement).all()


@router.get(
    "/{field_id}",
    response_model=FieldResponse,
)
def get_field(
    field_id: UUID,
    db: Session = Depends(get_db),
):
    return _get_field_or_404(field_id, db)


@router.patch(
    "/{field_id}",
    response_model=FieldResponse,
)
def update_field(
    field_id: UUID,
    field_data: FieldUpdate,
    db: Session = Depends(get_db),
):
    field = _get_field_or_404(field_id, db)
    update_data = field_data.model_dump(exclude_unset=True)

    if "farm_id" in update_data and update_data["farm_id"] is not None:
        _get_farm_or_404(update_data["farm_id"], db)

    for name, value in update_data.items():
        setattr(field, name, value)

    db.commit()
    db.refresh(field)

    return field


@router.delete(
    "/{field_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_field(
    field_id: UUID,
    db: Session = Depends(get_db),
):
    field = _get_field_or_404(field_id, db)
    db.delete(field)
    db.commit()

    return None