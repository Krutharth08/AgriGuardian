from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from database.models import Analysis, CropCycle, Farm, FarmAction, Field


def get_owned_farm_or_404(farm_id: UUID, owner_id: UUID, db: Session) -> Farm:
    farm = db.scalar(select(Farm).where(Farm.id == farm_id, Farm.owner_id == owner_id))
    if farm is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Farm not found")
    return farm


def get_owned_field_or_404(field_id: UUID, owner_id: UUID, db: Session) -> Field:
    field = db.scalar(
        select(Field)
        .join(Farm, Field.farm_id == Farm.id)
        .where(Field.id == field_id, Farm.owner_id == owner_id)
    )
    if field is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Field not found")
    return field


def ensure_farm_active(farm: Farm) -> None:
    if farm.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This farm is archived. Restore it before adding new records.")


def ensure_field_active(field: Field, db: Session) -> None:
    if field.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This field is archived. Restore it before adding new records.")
    farm = db.get(Farm, field.farm_id)
    if farm is not None:
        ensure_farm_active(farm)


def _history_exists(db: Session, field_ids: list, cycle_ids: list) -> bool:
    """True when analyses or recorded actions reference these fields/cycles."""
    for model in (Analysis, FarmAction):
        conditions = []
        if field_ids:
            conditions.append(model.field_id.in_(field_ids))
        if cycle_ids:
            conditions.append(model.crop_cycle_id.in_(cycle_ids))
        if conditions and db.scalar(select(exists().where(or_(*conditions)))):
            return True
    return False


def refuse_delete_with_history(db: Session, *, field_ids=(), cycle_ids=(), label: str) -> None:
    """Hard deletes must not erase or orphan saved observations and actions.

    Analyses reference fields and crop cycles without ON DELETE rules, so a
    delete used to fail inside PostgreSQL with a 500. Actions would silently
    lose their field link. Both cases now return 409 and point to archiving.
    """
    field_ids = list(field_ids)
    cycle_ids = list(cycle_ids)
    if field_ids:
        cycle_ids += list(db.scalars(select(CropCycle.id).where(CropCycle.field_id.in_(field_ids))).all())
    if not field_ids and not cycle_ids:
        return
    if _history_exists(db, field_ids, cycle_ids):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This {label} has saved analyses or actions. Archive it instead so its history is kept.",
        )
