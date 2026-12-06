"""Drone-feature background work: VIDEO_INFERENCE and AERIAL_SPOT_MAP jobs, and the sweeper.

Run by scripts/drone/run_drone_worker.py (the existing AI_INFERENCE worker is unchanged).
The ML functions (video_analysis.py, aerial_inference.py, owned by the ML agent) are
imported lazily so this module imports even when they are not installed.

No prediction is ever written on failure: the job and analysis/spot map are marked failed
with a generic, user-safe reason; the exception text stays in server logs / analyses.error.
"""
from __future__ import annotations

import concurrent.futures
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.services import orders as order_service
from backend.app.services import storage
from backend.app.services import store_matching
from backend.app.services.audit import write_audit
from backend.app.services.notifications import notify_user
from backend.app.services.spot_map import AerialObservation, MAX_ABSTAINED_FRACTION, build_grid, choose_grid_m, gsd_cm, score_cells
from database.models import (
    Analysis,
    BackgroundJob,
    DroneMission,
    MissionLog,
    ModelRegistryEntry,
    OperatorProfile,
    OrderOffer,
    OrderStatusHistory,
    SpotMap,
    SurveyImage,
    TreatmentOrder,
    User,
    UserNotification,
)
from database.session import SessionLocal


logger = logging.getLogger("agriguardian.drone_jobs")
ROOT = Path(__file__).resolve().parents[3]
VIDEO_JOB = "VIDEO_INFERENCE"
SPOT_MAP_JOB = "AERIAL_SPOT_MAP"
DRONE_JOB_TYPES = (VIDEO_JOB, SPOT_MAP_JOB)
VIDEO_BUDGET_S = 60.0
VIDEO_FAILURE = "Video inference failed. No prediction was saved. Check model readiness and try again."
SPOT_FAILURE = "Spot map processing failed. Use operator_manual or full_field."
AERIAL_MODEL_KEY = "aerial_spot_detector"


def _env(name: str, default: str) -> str:
    return os.getenv(name, default)


def upload_root() -> Path:
    path = Path(_env("AGRIGUARDIAN_DRONE_UPLOAD_DIR", "uploads/drone"))
    return path if path.is_absolute() else ROOT / path


def max_video_frames() -> int:
    return int(_env("AGRIGUARDIAN_VIDEO_MAX_FRAMES", "16"))


def spot_grid_m() -> float:
    return float(_env("AGRIGUARDIAN_SPOT_GRID_M", "5"))


def spot_max_cells() -> int:
    """QA-06: upper bound on spot-map grid cells; the cell size grows for large fields. Env: AGRIGUARDIAN_SPOT_MAX_CELLS."""
    try:
        return max(1, int(_env("AGRIGUARDIAN_SPOT_MAX_CELLS", "5000")))
    except ValueError:
        return 5000


def spot_grid_m_for(boundary: dict) -> float:
    """Cell size for a new spot map of this field: AGRIGUARDIAN_SPOT_GRID_M, or coarser so the grid stays within
    spot_max_cells(). Raises ValueError when the field is too large even for 50 m cells."""
    return choose_grid_m(boundary, spot_grid_m(), spot_max_cells())


def spot_dilate_cells() -> int:
    return int(_env("AGRIGUARDIAN_SPOT_DILATE_CELLS", "1"))


def relative_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path.resolve())


def resolve_stored(path_text: str) -> Path:
    """Resolve a stored path and refuse anything outside the drone upload directory.

    With Blob storage (AGRIGUARDIAN_STORAGE=blob) the file is fetched to that local path first when this
    instance does not have it; the containment check above runs before any download."""
    path = Path(path_text)
    path = (path if path.is_absolute() else ROOT / path).resolve()
    path.relative_to(upload_root().resolve())
    return storage.ensure_local(path)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- aerial model state
def aerial_model_state(db: Session) -> dict:
    """Released = aerial_inference.status() is "ready" AND an admin set the registry row to AVAILABLE."""
    registry = db.scalar(select(ModelRegistryEntry).where(ModelRegistryEntry.model_key == AERIAL_MODEL_KEY))
    registry_status = registry.status if registry else None
    try:
        from backend.app.services import aerial_inference  # ML agent module, imported lazily

        aerial_inference.load()
        status = dict(aerial_inference.status())
    except Exception as exc:  # noqa: BLE001 - missing module or load failure means unavailable
        logger.warning("Aerial model unavailable: %s", type(exc).__name__)
        status = {"state": "unavailable", "reason": "aerial model module is not installed or failed to load"}
    released = status.get("state") == "ready" and registry_status == "AVAILABLE"
    reason = None
    if status.get("state") != "ready":
        reason = status.get("reason") or f"aerial model state: {status.get('state')}"
    elif registry_status != "AVAILABLE":
        reason = "aerial model is not marked AVAILABLE in the model registry by an administrator"
    return {"released": released, "status": status, "registry_status": registry_status, "reason": reason}


# --------------------------------------------------------------------------- job claiming
def claim_job(db: Session, job_id: UUID, job_type: str) -> BackgroundJob | None:
    job = db.scalar(select(BackgroundJob).where(BackgroundJob.id == job_id, BackgroundJob.status == "QUEUED",
                                                BackgroundJob.job_type == job_type).with_for_update(skip_locked=True))
    if job is None:
        return None
    job.status = "RUNNING"
    job.started_at = utcnow()
    job.updated_at = job.started_at
    job.attempts += 1
    db.commit()
    return job


def next_job(db: Session) -> BackgroundJob | None:
    return db.scalar(select(BackgroundJob).where(BackgroundJob.status == "QUEUED", BackgroundJob.job_type.in_(DRONE_JOB_TYPES))
                     .order_by(BackgroundJob.queued_at).limit(1))


def _with_budget(fn, seconds: float):
    """Wall-clock budget. The worker thread cannot be killed; on timeout the job fails and the
    thread is left to finish in the background (sample_frames holds at most 16 frames)."""
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = executor.submit(fn)
    try:
        return future.result(timeout=seconds)
    finally:
        executor.shutdown(wait=False)


# --------------------------------------------------------------------------- video
def run_video_job(job_id: UUID, session_factory=SessionLocal) -> None:
    db: Session = session_factory()
    try:
        job = claim_job(db, job_id, VIDEO_JOB)
        if job is None:
            return
        analysis = db.get(Analysis, UUID(job.payload["analysis_id"]))
        if analysis is None or analysis.media_type != "video" or not analysis.video_path:
            raise RuntimeError("Video analysis record not found for the queued job")
        video_path = resolve_stored(analysis.video_path)
        from backend.app.services import video_analysis  # ML agent module, imported lazily

        result = _with_budget(
            lambda: video_analysis.analyze_video(video_path, expected_crop=analysis.crop_name, max_frames=max_video_frames()),
            VIDEO_BUDGET_S,
        )
        frame = result.get("representative_frame")
        if frame is not None:
            frame_path = video_path.with_name(f"{analysis.id}_frame.jpg")
            frame.convert("RGB").save(frame_path, format="JPEG", quality=90)
            storage.persist(frame_path, "image/jpeg")
            analysis.image_path = relative_path(frame_path)
        analysis.status = "completed"
        analysis.health_status = result["health_status"]
        analysis.health_confidence = result["health_confidence"]
        analysis.disease_name = result["condition"]
        analysis.confidence = result["confidence"]
        analysis.top_predictions = result["top_predictions"]
        analysis.condition_classifier_used = bool(result["condition_classifier_used"])
        analysis.abstained = bool(result["abstained"])
        analysis.crop_check = result.get("crop_check")
        analysis.model_name = result["model_name"]
        analysis.model_version = result["model_version"]
        analysis.inference_ms = result["inference_ms"]
        analysis.device = result["device"]
        analysis.frame_summary = {"media": result.get("media"), "frames": result.get("frames"), "aggregation": result.get("aggregation")}
        analysis.error = None
        now = utcnow()
        job.status = "COMPLETED"
        job.result = {"analysis_id": str(analysis.id), "status": analysis.status, "health_status": analysis.health_status,
                      "condition": analysis.disease_name, "confidence": analysis.confidence, "abstained": analysis.abstained,
                      "media_type": "video"}
        job.error = None
        job.completed_at = now
        job.updated_at = now
        notify_user(db, owner_id=analysis.owner_id, notification_type="AI_ANALYSIS_COMPLETED", title="Video analysis completed",
                    message=f"Aggregated result: {analysis.health_status}. Review the saved observation before deciding what to do next.",
                    resource_type="analysis", resource_id=analysis.id)
        write_audit(db, actor_id=analysis.owner_id, event_type="analysis.completed", resource_type="analysis", resource_id=analysis.id,
                    details={"media_type": "video", "health_status": analysis.health_status, "abstained": analysis.abstained,
                             "model_version": analysis.model_version})
        db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.exception("Video inference job failed id=%s", job_id)
        db.rollback()
        job = db.get(BackgroundJob, job_id)
        if job is not None and job.status == "RUNNING":
            now = utcnow()
            job.status = "FAILED"
            job.error = VIDEO_FAILURE
            job.completed_at = now
            job.updated_at = now
            analysis_id = (job.payload or {}).get("analysis_id")
            analysis = db.get(Analysis, UUID(analysis_id)) if analysis_id else None
            if analysis is not None:
                analysis.status = "failed"
                analysis.error = f"{type(exc).__name__}: {str(exc)[:500]}"
                write_audit(db, actor_id=analysis.owner_id, event_type="analysis.failed", resource_type="analysis",
                            resource_id=analysis.id, details={"media_type": "video"})
            db.commit()
    finally:
        db.close()


# --------------------------------------------------------------------------- spot map
def empty_grid_cells(boundary: dict, grid_m: float) -> list[dict]:
    return build_grid(boundary, grid_m, max_cells=spot_max_cells())


def run_spot_map_job(job_id: UUID, session_factory=SessionLocal) -> None:
    db: Session = session_factory()
    try:
        job = claim_job(db, job_id, SPOT_MAP_JOB)
        if job is None:
            return
        spot = db.get(SpotMap, UUID(job.payload["spot_map_id"]))
        if spot is None:
            raise RuntimeError("Spot map not found")
        spot.status = "running"
        spot.updated_at = utcnow()
        db.commit()
        mission = db.get(DroneMission, spot.survey_mission_id)
        order = db.get(TreatmentOrder, spot.order_id)
        from database.models import Field

        boundary = db.get(Field, order.field_id).boundary
        state = aerial_model_state(db)
        cells = empty_grid_cells(boundary, spot.grid_m)
        if not state["released"]:
            spot.status = "model_unavailable"
            spot.reason = state["reason"]
            spot.cells = cells
        else:
            from backend.app.services import aerial_inference

            model_status = state["status"]
            threshold = model_status.get("operating_threshold")
            camera = (mission.params or {}).get("camera") or {}
            observations, skipped = [], 0
            model_name = model_status.get("model_name")
            model_version = model_status.get("model_version")
            images = db.scalars(select(SurveyImage).where(SurveyImage.mission_id == mission.id).order_by(SurveyImage.uploaded_at)).all()
            for record in images:
                altitude = record.alt_agl_m or (mission.params or {}).get("altitude_m")
                if record.yaw_deg is None or not altitude or not camera.get("hfov_deg"):
                    skipped += 1
                    continue
                path = resolve_stored(record.file_path)
                with Image.open(path) as image:
                    image.load()
                    result = aerial_inference.analyze_aerial_image(
                        image.convert("RGB"), gsd_cm=gsd_cm(altitude, camera["hfov_deg"], record.width_px))
                model_name = result.get("model_name") or model_name
                model_version = result.get("model_version") or model_version
                if result.get("threshold") is not None:
                    threshold = result["threshold"]
                grid = result.get("grid") if result.get("status") in ("ok", "abstained") else None
                observations.append(AerialObservation(lat=record.lat, lon=record.lon, alt_agl_m=float(altitude),
                                                      yaw_deg=float(record.yaw_deg), hfov_deg=float(camera["hfov_deg"]),
                                                      width_px=record.width_px, height_px=record.height_px, grid=grid))
            if threshold is None:
                raise RuntimeError("Aerial model did not report an operating threshold")
            scored, fraction = score_cells(boundary, cells, observations, threshold=float(threshold), dilate=spot_dilate_cells())
            spot.cells = scored
            spot.threshold = float(threshold)
            spot.abstained_fraction = fraction
            spot.model_name = model_name
            spot.model_version = model_version
            reasons = []
            if skipped:
                reasons.append(f"{skipped} image(s) without yaw, altitude or camera HFOV were not used")
            if fraction > MAX_ABSTAINED_FRACTION:
                spot.status = "abstained"
                reasons.insert(0, f"{fraction:.0%} of cells have no usable prediction (limit {MAX_ABSTAINED_FRACTION:.0%})")
            else:
                spot.status = "ok"
            spot.reason = "; ".join(reasons) or None
        now = utcnow()
        spot.updated_at = now
        job.status = "COMPLETED"
        job.result = {"spot_map_id": str(spot.id), "status": spot.status}
        job.completed_at = now
        job.updated_at = now
        write_audit(db, actor_id=None, event_type="spot_map.completed", resource_type="spot_map", resource_id=spot.id,
                    details={"status": spot.status, "abstained_fraction": spot.abstained_fraction})
        operator = db.get(OperatorProfile, order.operator_id) if order.operator_id else None
        if operator is not None:
            order_service.notify(db, operator.user_id, "Spot map ready", f"Spot map status: {spot.status}.", order.id,
                                 notification_type="DRONE_SPOT_MAP")
        db.commit()
    except Exception:  # noqa: BLE001
        logger.exception("Spot map job failed id=%s", job_id)
        db.rollback()
        job = db.get(BackgroundJob, job_id)
        if job is not None and job.status == "RUNNING":
            now = utcnow()
            job.status = "FAILED"
            job.error = SPOT_FAILURE
            job.completed_at = now
            job.updated_at = now
            spot_id = (job.payload or {}).get("spot_map_id")
            spot = db.get(SpotMap, UUID(spot_id)) if spot_id else None
            if spot is not None:
                spot.status = "failed"
                spot.reason = SPOT_FAILURE
                spot.updated_at = now
            db.commit()
    finally:
        db.close()


def run_job(job: BackgroundJob, session_factory=SessionLocal) -> None:
    if job.job_type == VIDEO_JOB:
        run_video_job(job.id, session_factory)
    elif job.job_type == SPOT_MAP_JOB:
        run_spot_map_job(job.id, session_factory)


# --------------------------------------------------------------------------- sweeper
def _already_notified(db: Session, user_id: UUID, notification_type: str, resource_id) -> bool:
    return db.scalar(select(UserNotification.id).where(
        UserNotification.owner_id == user_id, UserNotification.notification_type == notification_type,
        UserNotification.resource_id == str(resource_id)).limit(1)) is not None


def sweep(db: Session, now: datetime | None = None) -> dict:
    """Expire offers, auto-close, alert on long flights and remind about unreported logs. Idempotent."""
    now = now or utcnow()
    counts = {"orders_refreshed": 0, "closed": 0, "flight_alerts": 0, "reporting_reminders": 0, "spot_maps_failed": 0}

    due_orders = set(db.scalars(select(OrderOffer.order_id).where(OrderOffer.status == "OFFERED", OrderOffer.expires_at <= now)).all())
    db.rollback()
    for order_id in due_orders:
        store_matching.refresh_order(db, order_id, now)
        counts["orders_refreshed"] += 1

    completed = db.execute(
        select(TreatmentOrder.id, OrderStatusHistory.created_at)
        .join(OrderStatusHistory, OrderStatusHistory.order_id == TreatmentOrder.id)
        .where(TreatmentOrder.status == "FLIGHT_COMPLETED", OrderStatusHistory.to_status == "FLIGHT_COMPLETED")
    ).all()
    db.rollback()
    latest: dict = {}
    for order_id, created in completed:
        latest[order_id] = max(created, latest.get(order_id, created))
    for order_id, completed_at in latest.items():
        if completed_at > now - order_service.AUTO_CLOSE_AFTER:
            continue
        order = order_service.lock_order(db, order_id)
        if order is not None and order.status == "FLIGHT_COMPLETED":
            order_service.transition(db, order, "CLOSED", None, "system", reason="auto-closed 14 days after completion", now=now)
            db.commit()
            counts["closed"] += 1
        else:
            db.rollback()

    in_flight = db.execute(
        select(TreatmentOrder.id, OrderStatusHistory.created_at)
        .join(OrderStatusHistory, OrderStatusHistory.order_id == TreatmentOrder.id)
        .where(TreatmentOrder.status == "IN_FLIGHT", OrderStatusHistory.to_status == "IN_FLIGHT")
    ).all()
    started: dict = {}
    for order_id, created in in_flight:
        started[order_id] = max(created, started.get(order_id, created))
    admins = db.scalars(select(User.id).where(User.role == "admin")).all()
    for order_id, started_at in started.items():
        if started_at > now - order_service.IN_FLIGHT_ALERT_AFTER:
            continue
        for admin_id in admins:
            if not _already_notified(db, admin_id, "DRONE_FLIGHT_OVERDUE", order_id):
                notify_user(db, owner_id=admin_id, notification_type="DRONE_FLIGHT_OVERDUE", title="Flight in progress for over 4 hours",
                            message="An order has been IN_FLIGHT for more than 4 hours. It is never auto-completed; contact the operator.",
                            resource_type="treatment_order", resource_id=order_id)
                counts["flight_alerts"] += 1
    db.commit()

    logs = db.scalars(select(MissionLog).where(MissionLog.outcome == "completed", MissionLog.reported_at.is_(None),
                                               MissionLog.is_simulation.is_(False),
                                               MissionLog.ended_at <= now - order_service.REPORTING_REMINDER_AFTER)).all()
    for log in logs:
        operator = db.get(OperatorProfile, log.operator_id)
        if operator is None or _already_notified(db, operator.user_id, "DRONE_REPORTING_REMINDER", log.id):
            continue
        notify_user(db, owner_id=operator.user_id, notification_type="DRONE_REPORTING_REMINDER", title="Spray report not marked as reported",
                    message="A completed spray log is not yet marked as reported. Export the CSV, report it as required, then mark it reported.",
                    resource_type="mission_log", resource_id=log.id)
        counts["reporting_reminders"] += 1
    db.commit()

    stuck = db.execute(select(SpotMap, BackgroundJob).join(BackgroundJob, SpotMap.job_id == BackgroundJob.id)
                       .where(SpotMap.status.in_(("queued", "running")), BackgroundJob.status == "FAILED")).all()
    for spot, _job in stuck:
        spot.status = "failed"
        spot.reason = SPOT_FAILURE
        spot.updated_at = now
        counts["spot_maps_failed"] += 1
    db.commit()
    return counts
