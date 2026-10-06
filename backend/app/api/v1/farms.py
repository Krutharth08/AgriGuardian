from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.schemas.farm import FarmCreate, FarmResponse, FarmUpdate
from database.models import Farm


router = APIRouter(
    prefix="/farms",
    tags=["Farms"],
)


@router.post(
    "",
    response_model=FarmResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_farm(
    farm_data: FarmCreate,
    db: Session = Depends(get_db),
):
    farm = Farm(
        name=farm_data.name,
        owner_name=farm_data.owner_name,
        state=farm_data.state,
        district=farm_data.district,
        village=farm_data.village,
    )

    db.add(farm)
    db.commit()
    db.refresh(farm)

    return farm


@router.get(
    "",
    response_model=list[FarmResponse],
)
def get_farms(
    db: Session = Depends(get_db),
):
    statement = select(Farm).order_by(Farm.created_at.desc())

    return db.scalars(statement).all()


@router.get(
    "/{farm_id}",
    response_model=FarmResponse,
)
def get_farm(
    farm_id: UUID,
    db: Session = Depends(get_db),
):
    farm = db.get(Farm, farm_id)

    if farm is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Farm not found",
        )

    return farm


@router.patch(
    "/{farm_id}",
    response_model=FarmResponse,
)
def update_farm(
    farm_id: UUID,
    farm_data: FarmUpdate,
    db: Session = Depends(get_db),
):
    farm = db.get(Farm, farm_id)

    if farm is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Farm not found",
        )

    update_data = farm_data.model_dump(
        exclude_unset=True,
    )

    for field, value in update_data.items():
        setattr(farm, field, value)

    db.commit()
    db.refresh(farm)

    return farm


@router.delete(
    "/{farm_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_farm(
    farm_id: UUID,
    db: Session = Depends(get_db),
):
    farm = db.get(Farm, farm_id)

    if farm is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Farm not found",
        )

    db.delete(farm)
    db.commit()

    return None