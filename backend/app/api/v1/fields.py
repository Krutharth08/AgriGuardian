import os
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.core.ownership import (
    ensure_farm_active,
    get_owned_farm_or_404,
    get_owned_field_or_404,
    refuse_delete_with_history,
)
from backend.app.schemas.field import FieldCreate, FieldResponse, FieldUpdate
from backend.app.services.audit import write_audit
from database.models import Farm, Field, TreatmentOrder


router = APIRouter(
    prefix="/fields",
    tags=["Fields"],
)

farms_router = APIRouter(
    prefix="/farms",
    tags=["Fields"],
)


def max_field_ha() -> float:
    """QA-07: largest field (ha) POST/PATCH /fields accept, typed or from the boundary. Env: AGRIGUARDIAN_MAX_FIELD_HA."""
    try:
        value = float(os.getenv("AGRIGUARDIAN_MAX_FIELD_HA", "1000"))
    except ValueError:
        return 1000.0
    return value if value > 0 else 1000.0


def _field_too_large() -> HTTPException:
    return HTTPException(status_code=422, detail={
        "code": "field_too_large", "message": f"A field can be at most {max_field_ha():g} ha. Check the boundary or the area."})


@router.post(
    "",
    response_model=FieldResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_field(
    field_data: FieldCreate,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    farm = get_owned_farm_or_404(field_data.farm_id, user.id, db)
    ensure_farm_active(farm)

    values = field_data.model_dump(exclude={"boundary"})
    if values["area_hectares"] is not None and field_data.boundary is None and values["area_hectares"] > max_field_ha():
        raise _field_too_large()
    if values["area_hectares"] is None:
        # Temporary value only: the NOT NULL column is overwritten with the
        # PostGIS-computed area below before the transaction commits.
        values["area_hectares"] = 0.01
    field = Field(**values)
    field.boundary = field_data.boundary.model_dump() if field_data.boundary else None
    db.add(field)
    if field.boundary is not None:
        db.flush()
        _set_area_from_boundary(field, db)
    db.commit()
    db.refresh(field)
    write_audit(db, actor_id=user.id, event_type="field.created", resource_type="field", resource_id=field.id, details={"name": field.name, "farm_id": str(field.farm_id)})
    db.commit()

    return field


@farms_router.get(
    "/{farm_id}/fields",
    response_model=list[FieldResponse],
)
def get_fields_for_farm(
    farm_id: UUID,
    include_archived: bool = Query(False, description="Include archived fields"),
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_owned_farm_or_404(farm_id, user.id, db)

    statement = select(Field).where(Field.farm_id == farm_id)
    if not include_archived:
        statement = statement.where(Field.archived_at.is_(None))

    return db.scalars(statement.order_by(Field.created_at.desc())).all()


@router.get(
    "/{field_id}",
    response_model=FieldResponse,
)
def get_field(
    field_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return get_owned_field_or_404(field_id, user.id, db)


@router.patch(
    "/{field_id}",
    response_model=FieldResponse,
)
def update_field(
    field_id: UUID,
    field_data: FieldUpdate,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    field = get_owned_field_or_404(field_id, user.id, db)
    update_data = field_data.model_dump(exclude_unset=True)
    archived = update_data.pop("archived", None)

    if "farm_id" in update_data and update_data["farm_id"] is not None and update_data["farm_id"] != field.farm_id:
        ensure_farm_active(get_owned_farm_or_404(update_data["farm_id"], user.id, db))

    # Drone security review S-14: the boundary a store/operator accepted and a plan was built for must not
    # change under an open drone treatment order. Cancel the order first, then edit the boundary.
    if "boundary" in update_data and db.scalar(select(TreatmentOrder.id).where(
            TreatmentOrder.field_id == field.id, TreatmentOrder.status.notin_(("CLOSED", "CANCELLED"))).limit(1)) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
            "code": "open_drone_order", "message": "This field has an open drone treatment order. Cancel or finish it before changing the boundary."})

    if update_data.get("area_hectares") is not None and update_data["area_hectares"] > max_field_ha() \
            and (update_data.get("boundary") if "boundary" in update_data else field.boundary) is None:
        raise _field_too_large()

    for name, value in update_data.items():
        setattr(field, name, value)
    if archived is True and field.archived_at is None:
        field.archived_at = datetime.now(timezone.utc)
    elif archived is False:
        field.archived_at = None

    # With a boundary, the PostGIS area is authoritative over a typed value.
    if field.boundary is not None and ({"boundary", "area_hectares"} & update_data.keys()):
        db.flush()
        _set_area_from_boundary(field, db)

    write_audit(
        db, actor_id=user.id, event_type="field.updated", resource_type="field", resource_id=field.id,
        details={"fields": sorted(field_data.model_fields_set), "archived": field.archived_at is not None},
    )
    db.commit()
    db.refresh(field)

    return field


def _set_area_from_boundary(field: Field, db: Session) -> None:
    valid, area = db.execute(
        text("SELECT ST_IsValid(boundary), ST_Area(boundary::geography) / 10000.0 FROM fields WHERE id = :field_id"),
        {"field_id": str(field.id)},
    ).one()
    if not valid:
        db.rollback()
        raise HTTPException(status_code=422, detail="Field boundary must be a valid, non-self-intersecting polygon.")
    if area is None or area <= 0:
        db.rollback()
        raise HTTPException(status_code=422, detail="Field boundary must have a positive area.")
    if area > max_field_ha():
        db.rollback()
        raise _field_too_large()
    field.area_hectares = float(area)


@router.delete(
    "/{field_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_field(
    field_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    field = get_owned_field_or_404(field_id, user.id, db)
    refuse_delete_with_history(db, field_ids=[field.id], label="field")
    write_audit(db, actor_id=user.id, event_type="field.deleted", resource_type="field", resource_id=field.id, details={"name": field.name})
    db.delete(field)
    db.commit()

    return None
