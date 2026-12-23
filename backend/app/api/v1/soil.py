"""Soil check: optional field photo, the farmer's soil type, Soil Health Card values -> sourced crop suggestions.

The soil type is always chosen by the farmer. No soil-photo model is released, so the photo is stored with the
check (for the farmer's record and for future reviewed training data) but never used to guess the soil type.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from PIL import Image, UnidentifiedImageError
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.core.ownership import ensure_field_active, get_owned_field_or_404
from backend.app.core.rate_limit import enforce
from backend.app.database import get_db
from backend.app.services import soil_guide, storage
from backend.app.services.audit import write_audit
from database.models import CropCycle, SoilCheck

router = APIRouter(prefix="/soil", tags=["Soil check"])

SOIL_UPLOAD_DIR = Path(os.getenv("AGRIGUARDIAN_SOIL_UPLOAD_DIR", str(Path(__file__).resolve().parents[4] / "uploads/soil")))
MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_PHOTO_PIXELS = 40_000_000
SUFFIX_BY_FORMAT = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}
LIMITS = {"ph": (0.0, 14.0), "ec_ds_m": (0.0, 50.0), "organic_carbon_pct": (0.0, 20.0),
          "nitrogen_kg_ha": (0.0, 2000.0), "phosphorus_kg_ha": (0.0, 500.0), "potassium_kg_ha": (0.0, 3000.0)}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def field_history(db: Session, field_id: UUID) -> list[dict]:
    """Crop cycles of a field, newest first, mapped to guide crop keys where possible."""
    cycles = db.scalars(select(CropCycle).where(CropCycle.field_id == field_id)
                        .order_by(CropCycle.sowing_date.desc().nullslast(), CropCycle.created_at.desc())).all()
    return [{"crop_cycle_id": str(cycle.id), "crop_name": cycle.crop_name, "crop": soil_guide.crop_key_for(cycle.crop_name),
             "season": cycle.season, "sowing_date": cycle.sowing_date.isoformat() if cycle.sowing_date else None,
             "status": cycle.status} for cycle in cycles]


def check_view(record: SoilCheck) -> dict:
    return {
        "id": str(record.id), "field_id": str(record.field_id) if record.field_id else None,
        "has_photo": bool(record.photo_path), "soil_type": record.soil_type, "soil_type_source": record.soil_type_source,
        "season": record.season, "previous_crop": record.previous_crop,
        "soil_test": {key: getattr(record, key) for key in LIMITS if getattr(record, key) is not None},
        "recommendations": record.recommendations, "created_at": record.created_at.isoformat(),
    }


def read_photo(payload: bytes) -> str:
    if len(payload) > MAX_PHOTO_BYTES:
        raise HTTPException(status_code=413, detail="Photo exceeds the 10 MB upload limit.")
    try:
        with Image.open(BytesIO(payload)) as decoded:
            image_format = decoded.format
            width, height = decoded.size
            decoded.verify()
        if image_format not in SUFFIX_BY_FORMAT:
            raise HTTPException(status_code=400, detail="Upload a JPEG, PNG, or WEBP photo.")
        if width * height > MAX_PHOTO_PIXELS:
            raise HTTPException(status_code=413, detail="Photo dimensions are too large.")
    except HTTPException:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid, decodable image.") from exc
    return image_format


@router.get("/options")
def soil_options(user: AuthenticatedUser = Depends(get_current_user)):
    data = soil_guide.guide()
    return {"soil_types": soil_guide.soil_type_options(), "seasons": list(soil_guide.SEASONS), "crops": soil_guide.crop_options(),
            "soil_type_model": {"released": False,
                                "reason": "No soil-photo model has passed testing yet, so you choose the soil type yourself."},
            "disclaimer": data["disclaimer"], "guide_version": data["version"]}


@router.get("/fields/{field_id}/history")
def soil_field_history(field_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    get_owned_field_or_404(field_id, user.id, db)
    history = field_history(db, field_id)
    keys = [item["crop"] for item in history]
    return {"field_id": str(field_id), "cycles": history, "previous_crop": keys[0] if keys else None,
            "same_crop_seasons": soil_guide.same_crop_run(keys)}


@router.post("/recommend")
def soil_preview(body: dict, user: AuthenticatedUser = Depends(get_current_user)):
    """Suggestions without saving (used while the farmer fills in the form)."""
    try:
        return soil_guide.recommend(soil_type=body.get("soil_type"), season=body.get("season"),
                                    previous_crop=body.get("previous_crop") or None,
                                    same_crop_seasons=int(body.get("same_crop_seasons") or 0),
                                    soil_test=_soil_test({key: body.get(key) for key in LIMITS}))
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _soil_test(values: dict) -> dict | None:
    cleaned = {}
    for key, value in values.items():
        if value is None or value == "":
            continue
        number = float(value)
        low, high = LIMITS[key]
        if not low <= number <= high:
            raise ValueError(f"{key} must be between {low:g} and {high:g}")
        cleaned[key] = number
    return cleaned or None


@router.post("/checks", status_code=status.HTTP_201_CREATED)
async def create_soil_check(
    soil_type: str = Form(...), season: str = Form(...), field_id: UUID | None = Form(None),
    previous_crop: str | None = Form(None), ph: float | None = Form(None), ec_ds_m: float | None = Form(None),
    organic_carbon_pct: float | None = Form(None), nitrogen_kg_ha: float | None = Form(None),
    phosphorus_kg_ha: float | None = Form(None), potassium_kg_ha: float | None = Form(None),
    photo: UploadFile | None = File(None),
    user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db),
):
    enforce("soil_check", user.id)
    same_run = 0
    if field_id is not None:
        ensure_field_active(get_owned_field_or_404(field_id, user.id, db), db)
        keys = [item["crop"] for item in field_history(db, field_id)]
        if not previous_crop and keys:
            previous_crop = keys[0]
        if previous_crop and keys and keys[0] == previous_crop:
            same_run = soil_guide.same_crop_run(keys)
    try:
        soil_test = _soil_test({"ph": ph, "ec_ds_m": ec_ds_m, "organic_carbon_pct": organic_carbon_pct,
                                "nitrogen_kg_ha": nitrogen_kg_ha, "phosphorus_kg_ha": phosphorus_kg_ha,
                                "potassium_kg_ha": potassium_kg_ha})
        result = soil_guide.recommend(soil_type=soil_type, season=season, previous_crop=previous_crop or None,
                                      same_crop_seasons=same_run, soil_test=soil_test)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    check_id = uuid4()
    photo_path = None
    if photo is not None and (photo.filename or photo.size):
        payload = await photo.read(MAX_PHOTO_BYTES + 1)
        if payload:
            image_format = read_photo(payload)
            SOIL_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
            stored = SOIL_UPLOAD_DIR / f"{check_id}{SUFFIX_BY_FORMAT[image_format]}"
            stored.write_bytes(payload)
            storage.persist(stored, f"image/{image_format.lower()}")
            photo_path = stored.name

    record = SoilCheck(id=check_id, owner_id=user.id, field_id=field_id, photo_path=photo_path, soil_type=soil_type,
                       soil_type_source="farmer", season=season, previous_crop=previous_crop or None,
                       recommendations=result, created_at=utcnow(), **(soil_test or {}))
    db.add(record)
    db.flush()
    write_audit(db, actor_id=user.id, event_type="soil_check.created", resource_type="soil_check", resource_id=record.id,
                details={"soil_type": soil_type, "season": season, "has_photo": bool(photo_path),
                         "suggestions": [item["crop"] for item in result["suggestions"]]})
    db.commit()
    db.refresh(record)
    return check_view(record)


@router.get("/checks")
def list_soil_checks(field_id: UUID | None = Query(None), limit: int = Query(20, ge=1, le=100),
                     user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    query = select(SoilCheck).where(SoilCheck.owner_id == user.id)
    if field_id is not None:
        query = query.where(SoilCheck.field_id == field_id)
    rows = db.scalars(query.order_by(SoilCheck.created_at.desc()).limit(limit)).all()
    return {"items": [check_view(row) for row in rows]}


@router.get("/checks/{check_id}")
def get_soil_check(check_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    record = db.scalar(select(SoilCheck).where(SoilCheck.id == check_id, SoilCheck.owner_id == user.id))
    if record is None:
        raise HTTPException(status_code=404, detail="Soil check not found")
    return check_view(record)
