from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.core.ownership import get_owned_farm_or_404, refuse_delete_with_history
from backend.app.schemas.farm import FarmCreate, FarmResponse, FarmUpdate
from backend.app.services.audit import write_audit
from database.models import Farm, Field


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
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    farm = Farm(
        owner_id=user.id,
        name=farm_data.name,
        owner_name=farm_data.owner_name,
        state=farm_data.state,
        district=farm_data.district,
        village=farm_data.village,
    )

    db.add(farm)
    db.commit()
    db.refresh(farm)
    write_audit(db, actor_id=user.id, event_type="farm.created", resource_type="farm", resource_id=farm.id, details={"name": farm.name})
    db.commit()

    return farm


@router.get(
    "",
    response_model=list[FarmResponse],
)
def get_farms(
    include_archived: bool = Query(False, description="Include archived farms"),
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    statement = select(Farm).where(Farm.owner_id == user.id)
    if not include_archived:
        statement = statement.where(Farm.archived_at.is_(None))

    return db.scalars(statement.order_by(Farm.created_at.desc())).all()


@router.get(
    "/{farm_id}",
    response_model=FarmResponse,
)
def get_farm(
    farm_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return get_owned_farm_or_404(farm_id, user.id, db)


@router.patch(
    "/{farm_id}",
    response_model=FarmResponse,
)
def update_farm(
    farm_id: UUID,
    farm_data: FarmUpdate,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    farm = get_owned_farm_or_404(farm_id, user.id, db)

    update_data = farm_data.model_dump(
        exclude_unset=True,
    )
    archived = update_data.pop("archived", None)

    for field, value in update_data.items():
        setattr(farm, field, value)
    if archived is True and farm.archived_at is None:
        farm.archived_at = datetime.now(timezone.utc)
    elif archived is False:
        farm.archived_at = None

    write_audit(
        db, actor_id=user.id, event_type="farm.updated", resource_type="farm", resource_id=farm.id,
        details={"fields": sorted(farm_data.model_fields_set), "archived": farm.archived_at is not None},
    )
    db.commit()
    db.refresh(farm)

    return farm


@router.delete(
    "/{farm_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_farm(
    farm_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    farm = get_owned_farm_or_404(farm_id, user.id, db)
    field_ids = list(db.scalars(select(Field.id).where(Field.farm_id == farm.id)).all())
    refuse_delete_with_history(db, field_ids=field_ids, label="farm")

    write_audit(db, actor_id=user.id, event_type="farm.deleted", resource_type="farm", resource_id=farm.id, details={"name": farm.name})
    db.delete(farm)
    db.commit()

    return None
