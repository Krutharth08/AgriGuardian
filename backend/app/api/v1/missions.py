"""Mission planning, approval, preflight, flight start, logs and spot maps (spec §E.7, §C.3).

The app never talks to a vehicle. A mission reaches a drone only when the licensed
operator downloads the approved `.plan` and loads it into a ground control station.
Gates enforced here (spec §A.3.3): approved spray mission bound to its plan SHA-256,
store load confirmation, and a PASS preflight younger than PREFLIGHT_VALID_MIN.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date, datetime, time, timedelta, timezone
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, status
from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from backend.app.api.v1.orders import SPRAY_ALLOWED, SURVEY_ALLOWED, FALLBACK_NOTICES, viewer_for
from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.core.rate_limit import enforce
from backend.app.core.roles import OperatorContext, operator_credentials_valid, problem, profile_is_active, require_operator
from backend.app.database import get_db
from backend.app.schemas.drone import (
    AbortRequest,
    MarkReported,
    MissionApprove,
    MissionLogCreate,
    MissionStart,
    PreflightCreate,
    SelectionUpdate,
    SprayMissionCreate,
    SurveyMissionCreate,
)
from backend.app.services import csv_export, drone_jobs, mission_planner, runtime, storage, weather
from backend.app.services import orders as order_service
from backend.app.services.audit import write_audit
from database.models import (
    BackgroundJob,
    ChemicalLoad,
    Drone,
    DroneMission,
    Farm,
    Field,
    MissionLog,
    OperatorProfile,
    PreflightCheck,
    SpotMap,
    StoreProfile,
    SurveyImage,
    TreatmentOrder,
    User,
)


router = APIRouter(tags=["Drone: Missions"])
IST = ZoneInfo("Asia/Kolkata")
MAX_SURVEY_IMAGE_BYTES = 25 * 1024 * 1024
MAX_SURVEY_IMAGE_PIXELS = 60_000_000
MAX_IMAGES_PER_REQUEST = 50
MAX_IMAGES_PER_MISSION = 1000
MAX_TELEMETRY_BYTES = 200 * 1024 * 1024
TELEMETRY_EXTENSIONS = {".ulg", ".bin", ".tlog"}
AREA_TOLERANCE = 1.05

CHECKLIST_COMMON = ["airspace_zone_green_confirmed", "drone_uin_matches", "rpc_valid", "vlos_maintained", "onsite_wind_checked",
                    "bystanders_cleared", "drone_preflight_inspection_done", "geofence_uploaded"]
CHECKLIST_SPRAY_ONLY = ["ppe_worn", "buffer_from_water_and_non_target_crops", "chemical_approved_for_drone_at_label_dose",
                        "chemical_batch_matches_load"]
DETECTS_COMPATIBLE = {"weed": {"weed"}, "disease": {"disease_symptom", "crop_stress"}, "pest": {"disease_symptom", "crop_stress"}}


def geofence_buffer_m() -> float:
    return float(os.getenv("AGRIGUARDIAN_GEOFENCE_BUFFER_M", "10"))


def _env_minutes(name: str, default: float) -> timedelta:
    try:
        value = float(os.getenv(name, str(default)))
    except ValueError:
        value = default
    return timedelta(minutes=max(0.0, value))


def log_future_skew() -> timedelta:
    """QA-03: how far in the future (device clock skew) a flight log time may be. Env: AGRIGUARDIAN_FLIGHT_LOG_CLOCK_SKEW_MIN."""
    return _env_minutes("AGRIGUARDIAN_FLIGHT_LOG_CLOCK_SKEW_MIN", 5)


def log_early_start() -> timedelta:
    """QA-03: how far before the mission's approval a flight may claim to have started (device clock skew and
    manually entered take-off times). Env: AGRIGUARDIAN_FLIGHT_LOG_EARLY_START_MIN."""
    return _env_minutes("AGRIGUARDIAN_FLIGHT_LOG_EARLY_START_MIN", 15)


def checklist_items(mission_type: str) -> list[str]:
    return CHECKLIST_COMMON + (CHECKLIST_SPRAY_ONLY if mission_type == "spray" else [])


def as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------ scoping
def _mission_in_scope(db: Session, user_id: UUID, mission_id: UUID):
    mission = db.get(DroneMission, mission_id)
    order = db.get(TreatmentOrder, mission.order_id) if mission else None
    viewer = viewer_for(db, user_id, order) if order else None
    if mission is None or viewer is None or not viewer.full_access:  # stores never see missions
        raise HTTPException(status_code=404, detail="Mission not found")
    return mission, order, viewer


def _operator_order(db: Session, ctx: OperatorContext, order_id: UUID, lock: bool = True) -> TreatmentOrder:
    # S-13: check scope before taking a row lock, so other operators cannot lock orders they do not own.
    if db.scalar(select(TreatmentOrder.id).where(TreatmentOrder.id == order_id, TreatmentOrder.operator_id == ctx.profile.id)) is None:
        raise HTTPException(status_code=404, detail="Order not found")
    order = order_service.lock_order(db, order_id) if lock else db.get(TreatmentOrder, order_id)
    if order is None or order.operator_id != ctx.profile.id:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


def _operator_mission(db: Session, ctx: OperatorContext, mission_id: UUID, lock: bool = True) -> tuple[DroneMission, TreatmentOrder]:
    mission = db.get(DroneMission, mission_id)
    if mission is None or db.scalar(select(TreatmentOrder.id).where(TreatmentOrder.id == mission.order_id,
                                                                    TreatmentOrder.operator_id == ctx.profile.id)) is None:
        raise HTTPException(status_code=404, detail="Mission not found")  # S-13: scope check before the row lock
    order = order_service.lock_order(db, mission.order_id) if lock else db.get(TreatmentOrder, mission.order_id)
    if order is None or order.operator_id != ctx.profile.id:
        raise HTTPException(status_code=404, detail="Mission not found")
    if lock:
        db.refresh(mission)
    return mission, order


def mission_links(db: Session, mission: DroneMission) -> dict:
    """Server-side state the operator UI needs across devices: spot map, preflight and log ids."""
    spot = db.scalar(select(SpotMap).where(SpotMap.survey_mission_id == mission.id).order_by(SpotMap.created_at.desc()).limit(1)) \
        if mission.mission_type == "survey" else None
    preflight = db.scalar(select(PreflightCheck).where(PreflightCheck.mission_id == mission.id)
                          .order_by(PreflightCheck.created_at.desc()).limit(1))
    log_id = db.scalar(select(MissionLog.id).where(MissionLog.mission_id == mission.id))
    latest = None
    if preflight is not None:
        created = as_utc(preflight.created_at)
        latest = {"id": str(preflight.id), "result": preflight.result, "created_at": created.isoformat(),
                  "valid_until": (created + order_service.PREFLIGHT_VALID).isoformat() if preflight.result == "PASS" else None,
                  "blocked_reasons": preflight.blocked_reasons or []}
    return {"latest_spot_map_id": str(spot.id) if spot else None, "latest_preflight": latest,
            "mission_log_id": str(log_id) if log_id else None}


def mission_view(mission: DroneMission, plan_result: dict | None = None, db: Session | None = None) -> dict:
    extras = (mission.params or {}).get("_display") or {}
    return {
        "id": str(mission.id), "order_id": str(mission.order_id), "mission_type": mission.mission_type, "status": mission.status,
        "autopilot": mission.autopilot, "params": {k: v for k, v in (mission.params or {}).items() if k != "_display"},
        "spray_cell_source": mission.spray_cell_source, "spot_map_id": str(mission.spot_map_id) if mission.spot_map_id else None,
        "waypoint_count": mission.waypoint_count, "spray_area_ha": mission.spray_area_ha, "est_distance_m": mission.est_distance_m,
        "est_duration_s": mission.est_duration_s, "plan_sha256": mission.plan_sha256, "geofence": mission.geofence,
        "path": extras.get("path"), "spray_segments": extras.get("spray_segments"),
        "approved_by": str(mission.approved_by) if mission.approved_by else None,
        "approved_at": mission.approved_at.isoformat() if mission.approved_at else None,
        "approved_plan_sha256": mission.approved_plan_sha256,
        "fallback_notice": FALLBACK_NOTICES.get(mission.spray_cell_source),
        "notes": extras.get("notes") or [],
        "created_at": mission.created_at.isoformat(),
        **(mission_links(db, mission) if db is not None else {"latest_spot_map_id": None, "latest_preflight": None, "mission_log_id": None}),
    }


def _supersede(db: Session, order: TreatmentOrder, mission_type: str, actor_id: UUID, now: datetime) -> int:
    old = db.scalars(select(DroneMission).where(DroneMission.order_id == order.id, DroneMission.mission_type == mission_type,
                                                DroneMission.status.in_(("DRAFT", "APPROVED")))).all()
    for mission in old:
        previous = mission.status
        mission.status = "SUPERSEDED"
        mission.updated_at = now
        write_audit(db, actor_id=actor_id, event_type="mission.superseded", resource_type="drone_mission", resource_id=mission.id,
                    details={"order_id": str(order.id), "previous_status": previous})
    return len(old)


def _store_mission(db: Session, *, order: TreatmentOrder, drone: Drone, mission_type: str, result: mission_planner.PlanResult,
                   actor_id: UUID, now: datetime, spray_cell_source: str | None = None, spot_map_id: UUID | None = None) -> DroneMission:
    if db.scalar(select(DroneMission.id).where(DroneMission.order_id == order.id, DroneMission.status == "IN_FLIGHT")) is not None:
        raise problem(409, "invalid_transition", "A mission of this order is in flight. Log or abort it first.")
    superseded = _supersede(db, order, mission_type, actor_id, now)
    params = dict(result.params)
    params["_display"] = {"path": result.path, "spray_segments": result.spray_segments, "notes": result.notes}
    mission = DroneMission(
        order_id=order.id, mission_type=mission_type, status="DRAFT", autopilot=drone.autopilot, params=params,
        spray_cell_source=spray_cell_source, spot_map_id=spot_map_id, plan_json=result.plan, plan_sha256=result.plan_sha256,
        geofence=result.geofence, waypoint_count=result.waypoint_count, spray_area_ha=result.spray_area_ha,
        est_distance_m=result.est_distance_m, est_duration_s=result.est_duration_s, created_by=actor_id, created_at=now, updated_at=now,
    )
    db.add(mission)
    db.flush()
    write_audit(db, actor_id=actor_id, event_type="mission.generated", resource_type="drone_mission", resource_id=mission.id,
                details={"order_id": str(order.id), "mission_type": mission_type, "plan_sha256": result.plan_sha256,
                         "spray_cell_source": spray_cell_source, "superseded": superseded})
    return mission


# ------------------------------------------------------------------ generate
@router.post("/orders/{order_id}/missions/survey", status_code=status.HTTP_201_CREATED)
def generate_survey(order_id: UUID, body: SurveyMissionCreate, ctx: OperatorContext = Depends(require_operator(verified=True)),
                    db: Session = Depends(get_db)):
    order = _operator_order(db, ctx, order_id)
    if order.status not in SURVEY_ALLOWED:
        raise problem(409, "invalid_transition", "A survey can be planned once an operator is assigned and before the order ends.")
    drone = db.get(Drone, order.drone_id)
    camera = body.camera.model_dump() if body.camera else drone.camera
    if not camera:
        raise HTTPException(status_code=422, detail="Camera information is required (hfov_deg, image_width_px, image_height_px).")
    boundary = db.get(Field, order.field_id).boundary
    try:
        result = mission_planner.plan_survey(boundary, autopilot=drone.autopilot, altitude_m=body.altitude_m, speed_mps=body.speed_mps,
                                             front_overlap=body.front_overlap, side_overlap=body.side_overlap, camera=camera,
                                             buffer_m=geofence_buffer_m())
    except mission_planner.PlanError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    mission = _store_mission(db, order=order, drone=drone, mission_type="survey", result=result, actor_id=ctx.user.id,
                             now=order_service.utcnow())
    db.commit()
    return mission_view(mission, db=db)


def _spot_map_for_order(db: Session, spot_map_id: UUID | None, order: TreatmentOrder) -> SpotMap:
    spot = db.get(SpotMap, spot_map_id) if spot_map_id else None
    if spot is None or spot.order_id != order.id:
        raise HTTPException(status_code=404, detail="Spot map not found")
    return spot


@router.post("/orders/{order_id}/missions/spray", status_code=status.HTTP_201_CREATED)
def generate_spray(order_id: UUID, body: SprayMissionCreate, ctx: OperatorContext = Depends(require_operator(verified=True)),
                   db: Session = Depends(get_db)):
    order = _operator_order(db, ctx, order_id)
    if order.status not in SPRAY_ALLOWED:
        raise problem(409, "invalid_transition", "A spray mission can be planned between operator assignment and take-off.")
    drone = db.get(Drone, order.drone_id)
    boundary = db.get(Field, order.field_id).boundary
    target_cells = None
    source = body.source
    spot_map_id = None
    if body.source in ("operator_manual", "aerial_model"):
        spot = _spot_map_for_order(db, body.spot_map_id, order)
        spot_map_id = spot.id
        cells_by_id = {cell["id"]: cell for cell in (spot.cells or [])}
        if body.source == "operator_manual":
            selection = spot.operator_selection or []
            if not selection:
                raise problem(409, "selection_required", "Select cells on the spot map first (operator_manual).")
            target_cells = [cells_by_id[cid]["polygon"] for cid in selection if cid in cells_by_id]
        else:
            state = drone_jobs.aerial_model_state(db)
            target_type = ((order.recommendation_snapshot or {}).get("entry") or {}).get("target_type")
            detects = (state["status"] or {}).get("detects")
            usable = spot.status == "ok" and state["released"] and detects in DETECTS_COMPATIBLE.get(target_type, set())
            if not usable:
                reason = state["reason"] or (f"spot map status is {spot.status}" if spot.status != "ok" else
                                             "the aerial model does not detect this kind of target")
                raise problem(409, "spot_map_not_usable",
                              f"The aerial spot map cannot be used ({reason}); use operator_manual or full_field. "
                              + FALLBACK_NOTICES["operator_manual"] + " / " + FALLBACK_NOTICES["full_field"])
            flagged = sorted(cid for cid, cell in cells_by_id.items() if cell.get("flagged"))
            selection = spot.operator_selection
            if selection and sorted(selection) != flagged:
                source = "aerial_model_edited"
                chosen = selection
            else:
                chosen = flagged
            if not chosen:
                raise problem(409, "spot_map_not_usable", "The spot map flags no cells; use operator_manual or full_field.")
            target_cells = [cells_by_id[cid]["polygon"] for cid in chosen if cid in cells_by_id]
    try:
        result = mission_planner.plan_spray(boundary, autopilot=drone.autopilot, spray_actuator=drone.spray_actuator,
                                            altitude_m=body.altitude_m, speed_mps=body.speed_mps, swath_m=body.swath_m or drone.spray_swath_m,
                                            buffer_m=geofence_buffer_m(), min_segment_m=body.min_segment_m, target_cells=target_cells)
    except mission_planner.PlanError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if spot_map_id is not None:  # QA-06: record the spot map's actual (possibly adaptive) cell size with the plan parameters
        result.params["grid_m"] = spot.grid_m
    mission = _store_mission(db, order=order, drone=drone, mission_type="spray", result=result, actor_id=ctx.user.id,
                             now=order_service.utcnow(), spray_cell_source=source, spot_map_id=spot_map_id)
    db.commit()
    return mission_view(mission, db=db)


# ------------------------------------------------------------------ read
@router.get("/missions/{mission_id}")
def get_mission(mission_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    mission, _order, _viewer = _mission_in_scope(db, user.id, mission_id)
    return mission_view(mission, db=db)


@router.get("/missions/{mission_id}/plan")
def get_plan(mission_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    mission, _order, _viewer = _mission_in_scope(db, user.id, mission_id)
    return Response(content=mission_planner.canonical_json(mission.plan_json), media_type="application/json",
                    headers={"X-Plan-SHA256": mission.plan_sha256})


@router.post("/missions/{mission_id}/approve")
def approve_mission(mission_id: UUID, body: MissionApprove, ctx: OperatorContext = Depends(require_operator(verified=True)),
                    db: Session = Depends(get_db)):
    mission, order = _operator_mission(db, ctx, mission_id)
    if mission.status != "DRAFT":
        raise problem(409, "invalid_transition", f"Only DRAFT missions can be approved (this one is {mission.status}).")
    allowed = SPRAY_ALLOWED if mission.mission_type == "spray" else SURVEY_ALLOWED
    if order.status not in allowed:
        raise problem(409, "invalid_transition", "The order is not in a state where this mission can be approved.")
    actual = mission_planner.plan_sha256(mission.plan_json)
    if body.plan_sha256 != mission.plan_sha256 or actual != mission.plan_sha256:
        raise problem(409, "plan_hash_mismatch", "The plan hash does not match the stored plan. Reload the plan and review it again.")
    now = order_service.utcnow()
    mission.status = "APPROVED"
    mission.approved_by = ctx.user.id
    mission.approved_at = now
    mission.approved_plan_sha256 = actual
    mission.updated_at = now
    write_audit(db, actor_id=ctx.user.id, event_type="mission.approved", resource_type="drone_mission", resource_id=mission.id,
                details={"order_id": str(order.id), "mission_type": mission.mission_type, "plan_sha256": actual})
    if mission.mission_type == "spray" and order.status == "OPERATOR_ASSIGNED":
        order_service.transition(db, order, "SPRAY_PLAN_APPROVED", ctx.user.id, "operator", now=now,
                                 details={"mission_id": str(mission.id)})
    db.commit()
    return mission_view(mission, db=db)


def _latest_preflight(db: Session, mission_id: UUID) -> PreflightCheck | None:
    return db.scalar(select(PreflightCheck).where(PreflightCheck.mission_id == mission_id)
                     .order_by(PreflightCheck.created_at.desc()).limit(1))


def _fresh_pass(preflight: PreflightCheck | None, now: datetime) -> bool:
    return (preflight is not None and preflight.result == "PASS"
            and as_utc(preflight.created_at) >= now - order_service.PREFLIGHT_VALID)


@router.get("/missions/{mission_id}/plan.download")
def download_plan(mission_id: UUID, ctx: OperatorContext = Depends(require_operator(verified=True)), db: Session = Depends(get_db)):
    mission, order = _operator_mission(db, ctx, mission_id, lock=False)
    if mission.status not in ("APPROVED", "IN_FLIGHT"):
        raise problem(409, "invalid_transition", "Only approved missions can be downloaded.")
    if order.status in order_service.TERMINAL:  # QA-04: applies to survey plans too
        raise problem(409, "order_ended", "The order has ended (cancelled or closed); its plans can no longer be downloaded.")
    if mission.mission_type == "spray":
        if order.status not in ("CHEMICAL_LOADED", "IN_FLIGHT"):
            raise problem(409, "invalid_transition", "The spray plan can be downloaded after the store confirmed the chemical load.")
        if mission.status == "APPROVED" and not _fresh_pass(_latest_preflight(db, mission.id), order_service.utcnow()):
            raise problem(409, "preflight_required", "Record a PASS preflight (valid 30 min) before downloading the spray plan.")
    if mission_planner.plan_sha256(mission.plan_json) != mission.approved_plan_sha256:
        raise problem(409, "plan_hash_mismatch", "The stored plan no longer matches its approval.")
    return Response(content=mission_planner.canonical_json(mission.plan_json), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="agriguardian-{str(mission.id)[:8]}.plan"',
                             "X-Plan-SHA256": mission.approved_plan_sha256})


@router.get("/missions/{mission_id}/plan.meta")
def plan_meta(mission_id: UUID, ctx: OperatorContext = Depends(require_operator(verified=True)), db: Session = Depends(get_db)):
    mission, _order = _operator_mission(db, ctx, mission_id, lock=False)
    return {"mission_id": str(mission.id), "plan_sha256": mission.approved_plan_sha256 or mission.plan_sha256,
            "approved_by": str(mission.approved_by) if mission.approved_by else None,
            "approved_at": mission.approved_at.isoformat() if mission.approved_at else None,
            "autopilot": mission.autopilot, "mission_type": mission.mission_type, "status": mission.status}


# ------------------------------------------------------------------ survey images & spot maps
_XMP_FLOAT = r'="?\s*([+-]?\d+(?:\.\d+)?)'


def _rational(value) -> float:
    try:
        return float(value)
    except TypeError:
        return float(value[0]) / float(value[1])


def _dms(values, ref) -> float:
    degrees, minutes, seconds = (_rational(v) for v in values)
    result = degrees + minutes / 60.0 + seconds / 3600.0
    return -result if str(ref).upper() in ("S", "W") else result


def extract_geotag(image: Image.Image, raw: bytes) -> dict | None:
    """GPS position (EXIF), altitude above ground and yaw (EXIF GPSImgDirection or DJI XMP), capture time."""
    exif = image.getexif()
    gps = exif.get_ifd(0x8825) if exif else {}
    if not gps or 2 not in gps or 4 not in gps:
        return None
    try:
        lat = _dms(gps[2], gps.get(1, "N"))
        lon = _dms(gps[4], gps.get(3, "E"))
    except (TypeError, ValueError, ZeroDivisionError, IndexError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    yaw = None
    alt_agl = None
    xmp = raw[:2_000_000].decode("latin-1", errors="ignore")
    for name in ("GimbalYawDegree", "FlightYawDegree"):
        match = re.search(r"drone-dji:" + name + _XMP_FLOAT, xmp)
        if match:
            yaw = float(match.group(1)) % 360.0
            break
    if yaw is None and 17 in gps:
        try:
            yaw = _rational(gps[17]) % 360.0
        except (TypeError, ValueError, ZeroDivisionError):
            yaw = None
    match = re.search(r"drone-dji:RelativeAltitude" + _XMP_FLOAT, xmp)
    if match:
        alt_agl = float(match.group(1))
        if not 0.5 <= alt_agl <= 500:
            alt_agl = None
    captured = None
    original = exif.get_ifd(0x8769).get(36867) if exif else None
    if isinstance(original, str):
        try:
            captured = datetime.strptime(original.strip(), "%Y:%m:%d %H:%M:%S").replace(tzinfo=IST)
        except ValueError:
            captured = None
    return {"lat": lat, "lon": lon, "yaw_deg": yaw, "alt_agl_m": alt_agl, "captured_at": captured}


@router.post("/missions/{mission_id}/survey-images")
async def upload_survey_images(mission_id: UUID, request: Request, ctx: OperatorContext = Depends(require_operator(verified=True)),
                               db: Session = Depends(get_db)):
    mission, order = _operator_mission(db, ctx, mission_id, lock=False)
    if mission.mission_type != "survey" or mission.status not in ("APPROVED", "IN_FLIGHT", "COMPLETED"):
        raise problem(409, "invalid_transition", "Images can be uploaded to an approved, flying or completed survey mission.")
    enforce("survey_upload", ctx.user.id, mission.id)
    form = await request.form(max_files=MAX_IMAGES_PER_REQUEST + 1)
    files = [item for key in ("images[]", "images") for item in form.getlist(key) if hasattr(item, "read")]
    if not files:
        raise HTTPException(status_code=422, detail="Attach images as multipart field images[].")
    if len(files) > MAX_IMAGES_PER_REQUEST:
        raise HTTPException(status_code=413, detail=f"At most {MAX_IMAGES_PER_REQUEST} images per request.")
    existing = db.scalar(select(func.count()).select_from(SurveyImage).where(SurveyImage.mission_id == mission.id)) or 0
    directory = drone_jobs.upload_root() / "survey" / str(mission.id)
    accepted, rejected = [], []
    now = order_service.utcnow()
    seen = set(db.scalars(select(SurveyImage.sha256).where(SurveyImage.mission_id == mission.id)).all())
    for upload in files:
        name = (upload.filename or "image")[:200]
        payload = await upload.read(MAX_SURVEY_IMAGE_BYTES + 1)
        if len(payload) > MAX_SURVEY_IMAGE_BYTES:
            rejected.append({"filename": name, "reason": "larger than 25 MB"})
            continue
        if existing + len(accepted) >= MAX_IMAGES_PER_MISSION:
            rejected.append({"filename": name, "reason": f"mission already has {MAX_IMAGES_PER_MISSION} images"})
            continue
        try:
            with Image.open(BytesIO(payload)) as probe:
                if probe.format != "JPEG":
                    rejected.append({"filename": name, "reason": "only JPEG is accepted"})
                    continue
                width, height = probe.size
                if width * height > MAX_SURVEY_IMAGE_PIXELS:
                    rejected.append({"filename": name, "reason": "more than 60 megapixels"})
                    continue
                geotag = extract_geotag(probe, payload)
                probe.verify()
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            rejected.append({"filename": name, "reason": "not a valid JPEG"})
            continue
        if geotag is None:
            rejected.append({"filename": name, "reason": "EXIF GPS position is required"})
            continue
        inside = db.execute(text(
            "SELECT ST_DWithin(boundary::geography, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography, 100) FROM fields WHERE id = :id"
        ), {"lon": geotag["lon"], "lat": geotag["lat"], "id": order.field_id}).scalar()
        if not inside:
            rejected.append({"filename": name, "reason": "GPS position is not within 100 m of the field"})
            continue
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen:
            rejected.append({"filename": name, "reason": "duplicate image"})
            continue
        seen.add(digest)
        directory.mkdir(parents=True, exist_ok=True)
        stored = directory / f"{uuid4()}.jpg"
        stored.resolve().relative_to(drone_jobs.upload_root().resolve())
        stored.write_bytes(payload)
        storage.persist(stored, "image/jpeg")  # no-op unless AGRIGUARDIAN_STORAGE=blob
        record = SurveyImage(mission_id=mission.id, file_path=drone_jobs.relative_path(stored), sha256=digest, lat=geotag["lat"],
                             lon=geotag["lon"], alt_agl_m=geotag["alt_agl_m"], yaw_deg=geotag["yaw_deg"], captured_at=geotag["captured_at"],
                             width_px=width, height_px=height, uploaded_by=ctx.user.id, uploaded_at=now)
        db.add(record)
        db.flush()
        accepted.append({"id": str(record.id), "sha256": digest, "yaw_known": geotag["yaw_deg"] is not None})
    write_audit(db, actor_id=ctx.user.id, event_type="survey_images.uploaded", resource_type="drone_mission", resource_id=mission.id,
                details={"accepted": len(accepted), "rejected": len(rejected)})
    db.commit()
    return {"accepted": accepted, "rejected": rejected}


def spot_map_view(spot: SpotMap, *, include_cells: bool = True) -> dict:
    """include_cells=False (QA-06) leaves out the cell list for answers that do not need it (PUT selection)."""
    view = {"id": str(spot.id), "survey_mission_id": str(spot.survey_mission_id), "order_id": str(spot.order_id), "status": spot.status,
            "grid_m": spot.grid_m, "cells": spot.cells, "cell_count": len(spot.cells or []),
            "operator_selection": spot.operator_selection or [],
            "model_name": spot.model_name, "model_version": spot.model_version, "threshold": spot.threshold,
            "abstained_fraction": spot.abstained_fraction, "reason": spot.reason, "job_id": str(spot.job_id) if spot.job_id else None,
            "assumptions": "Nadir camera and flat terrain assumed; positions can be off by several metres.",
            "created_at": spot.created_at.isoformat(), "updated_at": spot.updated_at.isoformat()}
    if not include_cells:
        view.pop("cells")
    return view


def _spot_grid_m(boundary: dict) -> float:
    try:
        return drone_jobs.spot_grid_m_for(boundary)
    except ValueError as exc:
        raise problem(422, "field_too_large_for_spot_map",
                      f"A spot map cannot be built for this field ({exc}). Plan a full-field spray instead.") from exc


@router.post("/missions/{mission_id}/spot-map", status_code=status.HTTP_202_ACCEPTED)
def request_spot_map(mission_id: UUID, background_tasks: BackgroundTasks, ctx: OperatorContext = Depends(require_operator(verified=True)),
                     db: Session = Depends(get_db)):
    mission, order = _operator_mission(db, ctx, mission_id)
    if mission.mission_type != "survey" or mission.status != "COMPLETED":
        raise problem(409, "invalid_transition", "A spot map needs a completed survey mission.")
    if order.status in order_service.TERMINAL:
        raise problem(409, "invalid_transition", "The order has ended.")
    if not db.scalar(select(func.count()).select_from(SurveyImage).where(SurveyImage.mission_id == mission.id)):
        raise problem(409, "survey_images_required", "Upload at least one survey image first.")
    # S-09: one spot-map job per survey at a time (the order row is locked), plus a rate limit, so the
    # worker cannot be flooded with jobs that each run the model over up to 1000 images.
    if db.scalar(select(SpotMap.id).where(SpotMap.survey_mission_id == mission.id, SpotMap.status.in_(("queued", "running")))) is not None:
        raise problem(409, "spot_map_in_progress", "A spot map for this survey is already being processed.")
    enforce("spot_map", ctx.user.id, mission.id)
    state = drone_jobs.aerial_model_state(db)
    now = order_service.utcnow()
    boundary = db.get(Field, order.field_id).boundary
    grid_m = _spot_grid_m(boundary)  # QA-06: bounded cell count; the chosen size is stored and used by the job and the planner
    spot = SpotMap(survey_mission_id=mission.id, order_id=order.id, grid_m=grid_m, created_at=now, updated_at=now, status="queued")
    job = None
    if not state["released"]:
        spot.status = "model_unavailable"
        spot.reason = state["reason"]
        spot.cells = drone_jobs.empty_grid_cells(boundary, grid_m)
        db.add(spot)
    else:
        db.add(spot)
        db.flush()
        job = BackgroundJob(id=uuid4(), owner_id=ctx.user.id, job_type=drone_jobs.SPOT_MAP_JOB, status="QUEUED",
                            payload={"spot_map_id": str(spot.id)}, queued_at=now, updated_at=now)
        db.add(job)
        db.flush()
        spot.job_id = job.id
    db.flush()
    write_audit(db, actor_id=ctx.user.id, event_type="spot_map.requested", resource_type="spot_map", resource_id=spot.id,
                details={"mission_id": str(mission.id), "status": spot.status})
    db.commit()
    if job is not None and runtime.is_vercel():
        # No long-lived drone worker on Vercel: start the job now; the scheduled job run is the fallback.
        runtime.run_after_response(background_tasks, drone_jobs.run_spot_map_job, job.id)
    return {"spot_map_id": str(spot.id), "job_id": str(job.id) if job else None, "status": spot.status, "reason": spot.reason}


def _spot_in_scope(db: Session, user_id: UUID, spot_map_id: UUID) -> tuple[SpotMap, TreatmentOrder]:
    spot = db.get(SpotMap, spot_map_id)
    order = db.get(TreatmentOrder, spot.order_id) if spot else None
    viewer = viewer_for(db, user_id, order) if order else None
    if spot is None or viewer is None or not viewer.full_access:
        raise HTTPException(status_code=404, detail="Spot map not found")
    return spot, order


@router.get("/spot-maps/{spot_map_id}")
def get_spot_map(spot_map_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    spot, _order = _spot_in_scope(db, user.id, spot_map_id)
    return spot_map_view(spot)


@router.put("/spot-maps/{spot_map_id}/selection")
def save_selection(spot_map_id: UUID, body: SelectionUpdate, ctx: OperatorContext = Depends(require_operator(verified=True)),
                   db: Session = Depends(get_db)):
    spot = db.get(SpotMap, spot_map_id)
    in_scope = spot is not None and db.scalar(select(TreatmentOrder.id).where(
        TreatmentOrder.id == spot.order_id, TreatmentOrder.operator_id == ctx.profile.id)) is not None  # S-13
    order = order_service.lock_order(db, spot.order_id) if in_scope else None
    if spot is None or order is None or order.operator_id != ctx.profile.id:
        raise HTTPException(status_code=404, detail="Spot map not found")
    if order.status not in SPRAY_ALLOWED:
        raise problem(409, "invalid_transition", "The selection can be changed only before take-off.")
    if spot.status in ("queued", "running"):
        raise problem(409, "invalid_transition", "The spot map is still being processed.")
    if not spot.cells:
        boundary = db.get(Field, order.field_id).boundary
        spot.grid_m = _spot_grid_m(boundary)
        spot.cells = drone_jobs.empty_grid_cells(boundary, spot.grid_m)
    known = {cell["id"] for cell in spot.cells}
    unknown = sorted(set(body.cell_ids) - known)
    if unknown:
        raise HTTPException(status_code=422, detail={"code": "unknown_cells", "message": "Cell ids are not on this grid.", "cell_ids": unknown[:20]})
    spot.operator_selection = sorted(set(body.cell_ids))
    spot.selection_edited_by = ctx.user.id
    spot.updated_at = order_service.utcnow()
    write_audit(db, actor_id=ctx.user.id, event_type="spot_map.selection_saved", resource_type="spot_map", resource_id=spot.id,
                details={"cells": len(spot.operator_selection)})
    db.commit()
    return spot_map_view(spot, include_cells=False)  # QA-06: the UI re-reads GET /spot-maps/{id} when it needs the cells


# ------------------------------------------------------------------ weather & preflight
def _field_point(db: Session, field_id: UUID) -> tuple[float, float]:
    row = db.execute(text("SELECT ST_Y(ST_PointOnSurface(boundary)), ST_X(ST_PointOnSurface(boundary)) FROM fields WHERE id = :id"),
                     {"id": field_id}).first()
    return float(row[0]), float(row[1])


@router.get("/missions/{mission_id}/weather")
def mission_weather(mission_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    mission, order, viewer = _mission_in_scope(db, user.id, mission_id)
    # S-07: keyed per user AND mission (§I.5 "per user"), so a read-only viewer (the farmer) cannot use
    # up the operator's preflight quota and block the safety gate.
    enforce("weather", user.id, mission.id)
    lat, lon = _field_point(db, order.field_id)
    record = weather.fetch(lat, lon)
    ok, reasons, limits = weather.evaluate(record, mission.mission_type)
    return {"weather_ok": ok, "blocked_reasons": reasons, "thresholds": limits, "weather": record}


def server_checks(db: Session, mission: DroneMission, order: TreatmentOrder, operator: OperatorProfile, now: datetime) -> list[str]:
    reasons = []
    today = now.date()
    if not operator_credentials_valid(operator, today):
        reasons.append("operator RPC expired, not verified or suspended")
    drone = db.get(Drone, order.drone_id) if order.drone_id else None
    if drone is None or not profile_is_active(drone):
        reasons.append("drone not verified or suspended")
    if mission.status != "APPROVED":
        reasons.append(f"mission is {mission.status}, not APPROVED and current")
    elif not mission.approved_plan_sha256 or mission_planner.plan_sha256(mission.plan_json) != mission.approved_plan_sha256:
        reasons.append("stored plan does not match its approved SHA-256")  # S-10: plan changed after approval
    if order.status in order_service.TERMINAL:
        reasons.append("order has ended")
    if mission.mission_type == "spray":
        store = db.get(StoreProfile, order.store_id) if order.store_id else None
        if store is None or not profile_is_active(store):
            reasons.append("store not verified or suspended")
        load = db.scalar(select(ChemicalLoad).where(ChemicalLoad.order_id == order.id))
        if load is None:
            reasons.append("chemical load not confirmed by the store")
        elif load.drone_id != order.drone_id:
            reasons.append("chemical load is on a different drone")
        if order.status != "CHEMICAL_LOADED":
            reasons.append(f"order is {order.status}, not CHEMICAL_LOADED")
    return reasons


@router.post("/missions/{mission_id}/preflight", status_code=status.HTTP_201_CREATED)
def record_preflight(mission_id: UUID, body: PreflightCreate, ctx: OperatorContext = Depends(require_operator(verified=True)),
                     db: Session = Depends(get_db)):
    mission, order = _operator_mission(db, ctx, mission_id, lock=False)
    items = checklist_items(mission.mission_type)
    unknown = sorted(set(body.checklist) - set(CHECKLIST_COMMON + CHECKLIST_SPRAY_ONLY))
    if unknown:
        raise HTTPException(status_code=422, detail={"code": "unknown_checklist_item", "message": "Unknown checklist items.", "items": unknown})
    enforce("weather", ctx.user.id, mission.id)
    now = order_service.utcnow()
    checklist = {item: bool(body.checklist.get(item, False)) for item in items}
    reasons = [f"checklist: {item} not confirmed" for item, value in checklist.items() if not value]
    reasons += server_checks(db, mission, order, db.get(OperatorProfile, ctx.profile.id), now)
    lat, lon = _field_point(db, order.field_id)
    record = weather.fetch(lat, lon)
    weather_ok, weather_reasons, limits = weather.evaluate(record, mission.mission_type)
    reasons = weather_reasons + reasons
    result = "PASS" if weather_ok and not reasons else "BLOCKED"
    check = PreflightCheck(mission_id=mission.id, operator_id=ctx.profile.id, weather=record, thresholds=limits, weather_ok=weather_ok,
                           checklist=checklist, result=result, blocked_reasons=reasons, created_at=now)
    db.add(check)
    db.flush()
    write_audit(db, actor_id=ctx.user.id, event_type="preflight.recorded", resource_type="drone_mission", resource_id=mission.id,
                details={"preflight_id": str(check.id), "result": result, "weather_ok": weather_ok, "reasons": len(reasons)})
    db.commit()
    return {"preflight_id": str(check.id), "result": result, "weather": record, "thresholds": limits, "weather_ok": weather_ok,
            "checklist": checklist, "blocked_reasons": reasons,
            "valid_until": (now + order_service.PREFLIGHT_VALID).isoformat() if result == "PASS" else None}


# ------------------------------------------------------------------ start / log / abort
@router.post("/missions/{mission_id}/start")
def start_mission(mission_id: UUID, body: MissionStart, ctx: OperatorContext = Depends(require_operator(verified=True)),
                  db: Session = Depends(get_db)):
    mission, order = _operator_mission(db, ctx, mission_id)
    now = order_service.utcnow()
    preflight = db.get(PreflightCheck, body.preflight_id)
    latest = _latest_preflight(db, mission.id)
    if preflight is None or preflight.mission_id != mission.id or latest is None or latest.id != preflight.id or not _fresh_pass(preflight, now):
        raise problem(409, "preflight_required", "A PASS preflight for this mission, recorded in the last 30 minutes, is required.")
    if mission.status != "APPROVED":
        raise problem(409, "invalid_transition", f"Only an APPROVED, current mission can start (this one is {mission.status}).")
    problems = server_checks(db, mission, order, db.get(OperatorProfile, ctx.profile.id), now)
    if problems:
        raise problem(409, "preflight_required", "Pre-flight conditions are no longer met: " + "; ".join(problems))
    if db.scalar(select(DroneMission.id).where(DroneMission.order_id == order.id, DroneMission.status == "IN_FLIGHT")) is not None:
        raise problem(409, "invalid_transition", "Another mission of this order is in flight.")
    mission.status = "IN_FLIGHT"
    mission.updated_at = now
    params = dict(mission.params or {})
    params["_started_at"] = now.isoformat()
    mission.params = params
    write_audit(db, actor_id=ctx.user.id, event_type="mission.started", resource_type="drone_mission", resource_id=mission.id,
                details={"order_id": str(order.id), "mission_type": mission.mission_type, "preflight_id": str(preflight.id)})
    if mission.mission_type == "spray":
        order_service.transition(db, order, "IN_FLIGHT", ctx.user.id, "operator", now=now, details={"mission_id": str(mission.id)})
    db.commit()
    return mission_view(mission, db=db)


async def _parse_log_request(request: Request) -> tuple[dict, object | None]:
    content_type = request.headers.get("content-type", "")
    if content_type.startswith("multipart/form-data"):
        form = await request.form(max_files=2)
        telemetry = form.get("telemetry")
        data = {key: value for key, value in form.items() if key != "telemetry" and isinstance(value, str)}
        for key in ("is_simulation",):
            if key in data:
                data[key] = data[key].strip().lower() in ("1", "true", "yes", "on")
        return data, telemetry if hasattr(telemetry, "read") else None
    try:
        return await request.json(), None
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=422, detail="Send JSON or multipart/form-data.") from exc


async def _store_telemetry(upload, mission_id: UUID) -> str:
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in TELEMETRY_EXTENSIONS:
        raise HTTPException(status_code=415, detail={"code": "unsupported_media", "message": "Telemetry must be .ulg, .bin or .tlog."})
    directory = drone_jobs.upload_root() / "telemetry"
    directory.mkdir(parents=True, exist_ok=True)
    stored = directory / f"{mission_id}-{uuid4()}{suffix}"
    stored.resolve().relative_to(drone_jobs.upload_root().resolve())
    total = 0
    with stored.open("wb") as handle:
        while True:
            chunk = await upload.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_TELEMETRY_BYTES:
                handle.close()
                stored.unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail="Telemetry exceeds 200 MB.")
            handle.write(chunk)
    storage.persist(stored, "application/octet-stream")  # no-op unless AGRIGUARDIAN_STORAGE=blob
    return drone_jobs.relative_path(stored)


def check_log_times(mission: DroneMission, started_at: datetime, ended_at: datetime, now: datetime) -> None:
    """QA-03: reject flight times that cannot be true. 422 with code log_time_in_future or log_time_before_approval."""
    started, ended = as_utc(started_at), as_utc(ended_at)
    latest = now + log_future_skew()
    if started > latest or ended > latest:
        raise problem(422, "log_time_in_future",
                      f"started_at and ended_at must not be in the future (allowed clock skew {log_future_skew().total_seconds() / 60:g} min).")
    if mission.approved_at is not None and started < as_utc(mission.approved_at) - log_early_start():
        raise problem(422, "log_time_before_approval",
                      "started_at is before the mission plan was approved; the flight cannot have started then.")


def _flight_record_mission(db: Session, ctx: OperatorContext, mission_id: UUID) -> tuple[DroneMission, TreatmentOrder]:
    """Scope for log/abort. QA-02: a verified operator as usual; an operator who is no longer verified (suspended,
    rejected, RPC lapsed) only for an IN_FLIGHT mission of an order assigned to them, so the flight record can
    still be captured. Everything else still needs a verified profile (403 profile_not_verified)."""
    _ensure_flight_record_allowed(db, ctx, mission_id)
    return _operator_mission(db, ctx, mission_id)


def _ensure_flight_record_allowed(db: Session, ctx: OperatorContext, mission_id: UUID) -> None:
    if profile_is_active(ctx.profile):
        return
    mission = db.get(DroneMission, mission_id)
    own_in_flight = mission is not None and mission.status == "IN_FLIGHT" and db.scalar(select(TreatmentOrder.id).where(
        TreatmentOrder.id == mission.order_id, TreatmentOrder.operator_id == ctx.profile.id)) is not None
    if not own_in_flight:
        raise problem(403, "profile_not_verified", "Your operator profile is not verified or is suspended.")


def _record_log(db: Session, ctx: OperatorContext, mission: DroneMission, order: TreatmentOrder, body: MissionLogCreate,
                telemetry_path: str | None, *, actor_role: str = "operator", actor_id: UUID | None = None,
                reason: str | None = None) -> MissionLog:
    actor_id = actor_id or ctx.user.id
    if mission.status != "IN_FLIGHT":
        raise problem(409, "invalid_transition", "A log can be submitted only for a mission that is in flight.")
    check_log_times(mission, body.started_at, body.ended_at, order_service.utcnow())
    if mission.mission_type == "spray" and body.outcome == "completed":
        if body.area_sprayed_ha is None or body.area_sprayed_ha <= 0:
            raise HTTPException(status_code=422, detail="area_sprayed_ha must be greater than 0 for a completed spray flight.")
        if body.area_sprayed_ha > (mission.spray_area_ha or 0) * AREA_TOLERANCE:
            raise HTTPException(status_code=422, detail="area_sprayed_ha exceeds the planned spray area by more than 5%.")
    now = order_service.utcnow()
    operator = db.get(OperatorProfile, ctx.profile.id)
    preflight = db.scalar(select(PreflightCheck).where(PreflightCheck.mission_id == mission.id, PreflightCheck.result == "PASS")
                          .order_by(PreflightCheck.created_at.desc()).limit(1))
    log = MissionLog(mission_id=mission.id, order_id=order.id, operator_id=operator.id, outcome=body.outcome, is_simulation=body.is_simulation,
                     started_at=body.started_at, ended_at=body.ended_at, area_sprayed_ha=body.area_sprayed_ha, spray_volume_l=body.spray_volume_l,
                     product_quantity_used=body.product_quantity_used, product_quantity_unit=body.product_quantity_unit,
                     preflight_id=preflight.id if preflight else None, telemetry_path=telemetry_path, notes=body.notes or None, created_at=now)
    drone = db.get(Drone, order.drone_id)
    log.drone_uin = drone.uin if drone else None
    log.operator_name = operator.full_name
    log.rpc_number = operator.rpc_number
    if mission.mission_type == "spray":
        entry = (order.recommendation_snapshot or {}).get("entry") or {}
        product = entry.get("product") or {}
        load = db.scalar(select(ChemicalLoad).where(ChemicalLoad.order_id == order.id))
        store = db.get(StoreProfile, order.store_id)
        log.product_key = order.product_key
        log.product_name = product.get("trade_name") or f"{product.get('active_ingredient')} {product.get('formulation')}"
        log.active_ingredient = product.get("active_ingredient")
        log.cib_rc_registration_no = product.get("cib_rc_registration_no")
        log.batch_number = load.batch_number if load else None
        log.store_name = store.business_name if store else None
        log.store_licence_number = store.licence_number if store else None
        missing = [name for name in ("product_key", "product_name", "active_ingredient", "batch_number", "drone_uin", "operator_name",
                                     "rpc_number", "store_name", "store_licence_number") if not getattr(log, name)]
        if missing:
            raise problem(409, "invalid_transition", "Required spray records are missing: " + ", ".join(missing))
    db.add(log)
    mission.status = "COMPLETED" if body.outcome == "completed" else "ABORTED"
    mission.updated_at = now
    db.flush()
    write_audit(db, actor_id=actor_id, event_type="mission_log.submitted", resource_type="mission_log", resource_id=log.id,
                details={"mission_id": str(mission.id), "outcome": body.outcome, "is_simulation": body.is_simulation,
                         "actor_role": actor_role, "operator_active": profile_is_active(operator)})
    if body.outcome == "aborted":
        write_audit(db, actor_id=actor_id, event_type="mission.aborted", resource_type="drone_mission", resource_id=mission.id,
                    details={"order_id": str(order.id), "actor_role": actor_role, **({"reason": reason[:500]} if reason else {})})
    if mission.mission_type == "spray":
        target = "FLIGHT_COMPLETED" if body.outcome == "completed" else "CHEMICAL_LOADED"
        default_reason = None if body.outcome == "completed" else "flight aborted; a new approved plan and preflight are needed"
        order_service.transition(db, order, target, actor_id, actor_role, now=now,
                                 reason=f"aborted by an administrator: {reason}" if reason else default_reason,
                                 details={"mission_id": str(mission.id)})
    return log


def log_view(log: MissionLog) -> dict:
    data = {column.name: getattr(log, column.name) for column in MissionLog.__table__.columns}
    for key, value in list(data.items()):
        if isinstance(value, (datetime, date)):
            data[key] = value.isoformat()
        elif isinstance(value, UUID):
            data[key] = str(value)
    data.pop("telemetry_path", None)
    data["has_telemetry"] = bool(log.telemetry_path)
    return data


@router.post("/missions/{mission_id}/log", status_code=status.HTTP_201_CREATED)
async def submit_log(mission_id: UUID, request: Request, ctx: OperatorContext = Depends(require_operator(verified=False)),
                     db: Session = Depends(get_db)):
    _ensure_flight_record_allowed(db, ctx, mission_id)  # QA-02: answer 403 before reading a body we would not accept
    data, telemetry = await _parse_log_request(request)
    try:
        body = MissionLogCreate.model_validate(data)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=json.loads(exc.json(include_url=False))) from exc
    mission, order = _flight_record_mission(db, ctx, mission_id)
    if mission.status != "IN_FLIGHT":
        raise problem(409, "invalid_transition", "A log can be submitted only for a mission that is in flight.")
    check_log_times(mission, body.started_at, body.ended_at, order_service.utcnow())  # before any telemetry is stored
    telemetry_path = await _store_telemetry(telemetry, mission.id) if telemetry is not None else None
    log = _record_log(db, ctx, mission, order, body, telemetry_path)
    db.commit()
    return log_view(log)


@router.post("/missions/{mission_id}/abort", status_code=status.HTTP_201_CREATED)
def abort_mission(mission_id: UUID, body: AbortRequest | None = None, ctx: OperatorContext = Depends(require_operator(verified=False)),
                  db: Session = Depends(get_db)):
    body = body or AbortRequest()
    mission, order = _flight_record_mission(db, ctx, mission_id)  # QA-02
    if mission.status != "IN_FLIGHT":
        raise problem(409, "invalid_transition", "Only a mission in flight can be aborted.")
    now = order_service.utcnow()
    started = body.started_at or datetime.fromisoformat((mission.params or {}).get("_started_at") or now.isoformat())
    log_body = MissionLogCreate(outcome="aborted", is_simulation=body.is_simulation, started_at=as_utc(started),
                                ended_at=as_utc(body.ended_at or now), area_sprayed_ha=body.area_sprayed_ha,
                                spray_volume_l=body.spray_volume_l, product_quantity_used=body.product_quantity_used,
                                product_quantity_unit=body.product_quantity_unit, notes=body.notes)
    log = _record_log(db, ctx, mission, order, log_body, None)
    db.commit()
    return log_view(log)


@router.post("/mission-logs/{log_id}/mark-reported")
def mark_reported(log_id: UUID, body: MarkReported, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    log = db.get(MissionLog, log_id)
    operator = db.scalar(select(OperatorProfile).where(OperatorProfile.user_id == user.id))
    record = db.get(User, user.id)
    is_admin = record is not None and record.role == "admin"
    if log is None or not (is_admin or (operator is not None and log.operator_id == operator.id)):
        raise HTTPException(status_code=404, detail="Mission log not found")
    if log.reported_at is not None:
        raise problem(409, "already_reported", "This log is already marked as reported.")
    if body.reported_on > datetime.now(IST).date():
        raise HTTPException(status_code=422, detail="reported_on cannot be in the future")
    log.reported_at = datetime.combine(body.reported_on, time(0, 0), IST)
    write_audit(db, actor_id=user.id, event_type="mission_log.marked_reported", resource_type="mission_log", resource_id=log.id,
                details={"reported_on": body.reported_on.isoformat(), "reference": body.reference or None})
    db.commit()
    return log_view(log)


# ------------------------------------------------------------------ CSV export
def export_logs_csv(db: Session, *, actor_id: UUID, operator_id: UUID | None, date_from: date | None, date_to: date | None,
                    include_simulation: bool) -> Response:
    enforce("csv_export", actor_id)
    statement = select(MissionLog)
    if operator_id is not None:
        statement = statement.where(MissionLog.operator_id == operator_id)
    if not include_simulation:
        statement = statement.where(MissionLog.is_simulation.is_(False))
    if date_from is not None:
        statement = statement.where(MissionLog.started_at >= datetime.combine(date_from, time(0, 0), IST))
    if date_to is not None:
        statement = statement.where(MissionLog.started_at < datetime.combine(date_to + timedelta(days=1), time(0, 0), IST))
    logs = db.scalars(statement.order_by(MissionLog.started_at).limit(100000)).all()
    rows = []
    for log in logs:
        order = db.get(TreatmentOrder, log.order_id)
        field = db.get(Field, order.field_id)
        farm = db.get(Farm, field.farm_id) if field else None
        drone = db.get(Drone, order.drone_id) if order.drone_id else None
        preflight = db.get(PreflightCheck, log.preflight_id) if log.preflight_id else None
        current = ((preflight.weather or {}).get("current") or {}) if preflight else {}
        lat, lon = _field_point(db, order.field_id)
        product = ((order.recommendation_snapshot or {}).get("entry") or {}).get("product") or {}
        rows.append({
            "log_id": log.id, "order_id": log.order_id, "is_simulation": log.is_simulation, "outcome": log.outcome,
            "date_ist": csv_export.ist(log.started_at, "%Y-%m-%d"), "start_time_ist": csv_export.ist(log.started_at, "%H:%M:%S"),
            "end_time_ist": csv_export.ist(log.ended_at, "%H:%M:%S"), "state": farm.state if farm else None,
            "district": farm.district if farm else None, "village": farm.village if farm else None,
            "field_lat": f"{lat:.4f}", "field_lon": f"{lon:.4f}", "crop": order.crop_name, "target_condition": order.target_condition,
            "product_name": log.product_name, "active_ingredient": log.active_ingredient, "formulation": product.get("formulation"),
            "cib_rc_registration_no": log.cib_rc_registration_no, "batch_number": log.batch_number,
            "product_quantity_used": log.product_quantity_used, "product_quantity_unit": log.product_quantity_unit,
            "spray_volume_l": log.spray_volume_l, "area_sprayed_ha": log.area_sprayed_ha, "drone_uin": log.drone_uin,
            "drone_make_model": drone.make_model if drone else None, "operator_name": log.operator_name, "rpc_number": log.rpc_number,
            "store_name": log.store_name, "store_licence_number": log.store_licence_number,
            "wind_kmh": current.get("wind_speed_10m"), "gust_kmh": current.get("wind_gusts_10m"), "temp_c": current.get("temperature_2m"),
            "preflight_id": log.preflight_id, "reported_at": log.reported_at.isoformat() if log.reported_at else None, "notes": log.notes,
        })
    write_audit(db, actor_id=actor_id, event_type="csv.exported", resource_type="mission_log", resource_id=None,
                details={"rows": len(rows), "include_simulation": include_simulation, "scope": "own" if operator_id else "all"})
    db.commit()
    return Response(content=csv_export.render(rows).encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="agriguardian-mission-logs.csv"'})


@router.get("/mission-logs/export.csv")
def operator_export_csv(from_: date | None = Query(None, alias="from"), to: date | None = None, include_simulation: bool = False,
                        ctx: OperatorContext = Depends(require_operator(verified=False)), db: Session = Depends(get_db)):
    return export_logs_csv(db, actor_id=ctx.user.id, operator_id=ctx.profile.id, date_from=from_, date_to=to,
                           include_simulation=include_simulation)
