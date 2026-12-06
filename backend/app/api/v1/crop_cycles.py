from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.core.ownership import ensure_field_active, get_owned_field_or_404, refuse_delete_with_history
from backend.app.schemas.crop_cycle import (
    CropCycleCreate,
    CropCycleResponse,
    CropCycleUpdate,
    CropRecordDetails,
)
from backend.app.services.audit import write_audit
from database.models import CropCatalog, CropCycle


router = APIRouter(
    prefix="/fields/{field_id}/crop-cycles",
    tags=["Crop Cycles"],
)


def _resolve_crop(value: str, db: Session) -> CropCatalog:
    normalized = value.strip().casefold()
    for crop in db.scalars(select(CropCatalog).where(CropCatalog.active.is_(True))).all():
        if normalized == crop.name.casefold() or any(normalized == alias.casefold() for alias in crop.aliases):
            return crop
    raise HTTPException(status_code=422, detail="Select a crop from the crop catalog.")


def _validate_stage(crop: CropCatalog, stage: str) -> str:
    normalized = stage.strip().casefold()
    for valid_stage in crop.growth_stages:
        if normalized == valid_stage.casefold():
            return valid_stage
    raise HTTPException(status_code=422, detail="Select a growth stage from this crop's catalog.")


DETAIL_FIELDS = tuple(CropRecordDetails.model_fields)
SOWN_AREA_TOLERANCE = 1.05  # spec section 2: sown area may exceed the recorded field area by at most 5 %


def _validate_record_details(field, values: dict) -> None:
    """Cross-field rules for the farm planning crop record (values = state after the change)."""
    sown = values.get("sown_area_ha")
    field_area = getattr(field, "area_hectares", None)
    if sown is not None and field_area and sown > field_area * SOWN_AREA_TOLERANCE + 1e-9:  # REVIEW Q-03: float slack at exactly +5%
        raise HTTPException(
            status_code=422,
            detail=f"sown_area_ha ({sown:g} ha) cannot be more than the field area ({field_area:g} ha) + 5%.",
        )
    if values.get("actual_yield_kg") is not None and values.get("status") != "HARVESTED" and values.get("actual_harvest_date") is None:
        raise HTTPException(
            status_code=422,
            detail="actual_yield_kg can be recorded only after harvest: set status HARVESTED or actual_harvest_date.",
        )


@router.post(
    "",
    response_model=CropCycleResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_crop_cycle(
    field_id: UUID,
    crop_data: CropCycleCreate,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    field = get_owned_field_or_404(field_id, user.id, db)
    ensure_field_active(field, db)

    crop = _resolve_crop(crop_data.crop_name, db)
    growth_stage = _validate_stage(crop, crop_data.growth_stage)
    details = {name: getattr(crop_data, name) for name in DETAIL_FIELDS}
    _validate_record_details(field, {**details, "status": crop_data.status, "actual_harvest_date": crop_data.actual_harvest_date})
    crop_cycle = CropCycle(
        field_id=field_id,
        crop_name=crop.name,
        growth_stage=growth_stage,
        variety=crop_data.variety,
        season=crop_data.season,
        sowing_date=crop_data.sowing_date,
        expected_harvest_date=crop_data.expected_harvest_date,
        actual_harvest_date=crop_data.actual_harvest_date,
        status=crop_data.status,
        **details,
    )

    db.add(crop_cycle)
    db.commit()
    db.refresh(crop_cycle)
    write_audit(db, actor_id=user.id, event_type="crop_cycle.created", resource_type="crop_cycle", resource_id=crop_cycle.id, details={"crop_name": crop_cycle.crop_name, "field_id": str(crop_cycle.field_id)})
    db.commit()

    return crop_cycle


@router.get(
    "",
    response_model=list[CropCycleResponse],
)
def get_crop_cycles(
    field_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_owned_field_or_404(field_id, user.id, db)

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
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_owned_field_or_404(field_id, user.id, db)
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
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    field = get_owned_field_or_404(field_id, user.id, db)
    crop_cycle = db.get(CropCycle, crop_cycle_id)

    if crop_cycle is None or crop_cycle.field_id != field_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Crop cycle not found",
        )

    update_data = crop_data.model_dump(
        exclude_unset=True,
    )

    crop_changed = "crop_name" in update_data
    if crop_changed or "growth_stage" in update_data:
        crop = _resolve_crop(update_data.get("crop_name", crop_cycle.crop_name), db)
        if crop_changed:
            update_data["crop_name"] = crop.name
        # Changing the crop must re-check the stored stage against the new
        # crop's stages; previously an invalid stage could be kept.
        update_data["growth_stage"] = _validate_stage(crop, update_data.get("growth_stage", crop_cycle.growth_stage))

    sowing = update_data.get("sowing_date", crop_cycle.sowing_date)
    for harvest_name in ("expected_harvest_date", "actual_harvest_date"):
        harvest = update_data.get(harvest_name, getattr(crop_cycle, harvest_name))
        if sowing and harvest and harvest < sowing:
            raise HTTPException(status_code=422, detail=f"{harvest_name} cannot be before sowing_date")

    merged = {name: update_data.get(name, getattr(crop_cycle, name)) for name in (*DETAIL_FIELDS, "status", "actual_harvest_date")}
    _validate_record_details(field, merged)

    for name, value in update_data.items():
        setattr(crop_cycle, name, value)

    write_audit(db, actor_id=user.id, event_type="crop_cycle.updated", resource_type="crop_cycle", resource_id=crop_cycle.id, details={"fields": sorted(crop_data.model_fields_set)})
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
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_owned_field_or_404(field_id, user.id, db)
    crop_cycle = db.get(CropCycle, crop_cycle_id)

    if crop_cycle is None or crop_cycle.field_id != field_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Crop cycle not found",
        )

    refuse_delete_with_history(db, cycle_ids=[crop_cycle.id], label="crop cycle")
    write_audit(db, actor_id=user.id, event_type="crop_cycle.deleted", resource_type="crop_cycle", resource_id=crop_cycle.id, details={"crop_name": crop_cycle.crop_name})
    db.delete(crop_cycle)
    db.commit()

    return None
