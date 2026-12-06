"""Short crop video analysis (spec §E.1, §I.4).

The API only validates and stores the clip (size streamed and counted, container from
magic bytes, header-level probe for codec/duration/resolution/fps). Decoding and
inference happen only in the drone worker (VIDEO_INFERENCE job).
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile, status
from starlette.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.core.ownership import ensure_field_active, get_owned_field_or_404
from backend.app.core.rate_limit import enforce
from backend.app.core.roles import problem
from backend.app.database import get_db
from backend.app.schemas.analysis import AnalysisRecordResponse
from backend.app.services import drone_jobs, runtime, storage
from backend.app.services import orders as order_service
from backend.app.services.audit import write_audit
from database.models import Analysis, BackgroundJob, CropCycle


router = APIRouter(prefix="/video-analyses", tags=["Drone: Video analysis"])
MAX_NOTES_LENGTH = 5000
MIN_SECONDS = 2.0
MAX_WIDTH, MAX_HEIGHT, MAX_FPS = 3840, 2160, 60.0
CHUNK = 1024 * 1024
ALLOWED_CONTAINERS_FALLBACK = {"mp4", "mov", "webm"}
ALLOWED_CODECS_FALLBACK = {"h264", "hevc", "vp8", "vp9", "av1"}
# Security S-05: the header probe parses an untrusted container with FFmpeg. It runs in a worker
# thread (never on the event loop) and the request gives up after this many seconds.
PROBE_TIMEOUT_S = 20.0


def max_bytes() -> int:
    return int(float(os.getenv("AGRIGUARDIAN_VIDEO_MAX_MB", "50")) * 1024 * 1024)


def max_seconds() -> float:
    return float(os.getenv("AGRIGUARDIAN_VIDEO_MAX_SECONDS", "30"))


def sniff_container(head: bytes) -> str | None:
    """Container family from magic bytes: ISO-BMFF (`ftyp` box) for MP4/MOV, EBML header for WebM."""
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "mov" if head[8:10] == b"qt" else "mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm"
    return None


def unsupported(message: str) -> HTTPException:
    return problem(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "unsupported_media", message)


class VideoAnalysisResponse(AnalysisRecordResponse):
    media_type: str = "video"
    frame_summary: dict | None = None
    analysis_type: str | None = None


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def create_video_analysis(
    background_tasks: BackgroundTasks,
    video: UploadFile = File(...),
    field_id: UUID | None = Form(None),
    crop_cycle_id: UUID | None = Form(None),
    notes: str | None = Form(None),
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    notes = notes.strip() if notes else None
    if notes and len(notes) > MAX_NOTES_LENGTH:
        raise HTTPException(status_code=422, detail=f"Field notes must be {MAX_NOTES_LENGTH} characters or fewer.")
    field = get_owned_field_or_404(field_id, user.id, db) if field_id else None
    crop_cycle = db.get(CropCycle, crop_cycle_id) if crop_cycle_id else None
    if crop_cycle_id and crop_cycle is None:
        raise HTTPException(status_code=404, detail="Crop cycle not found")
    if crop_cycle is not None:
        get_owned_field_or_404(crop_cycle.field_id, user.id, db)
        if field is not None and crop_cycle.field_id != field.id:
            raise HTTPException(status_code=400, detail="Crop cycle does not belong to the specified field")
        field_id = crop_cycle.field_id
    if field_id is not None:
        ensure_field_active(get_owned_field_or_404(field_id, user.id, db), db)
    enforce("video_upload", user.id)

    directory = drone_jobs.upload_root() / "videos"
    directory.mkdir(parents=True, exist_ok=True)
    analysis_id = uuid4()
    temp_path = directory / f".{analysis_id}.part"
    temp_path.resolve().relative_to(drone_jobs.upload_root().resolve())
    limit = max_bytes()
    total = 0
    head = b""
    stored_path: Path | None = None
    try:
        with temp_path.open("wb") as handle:
            while True:
                chunk = await video.read(CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise HTTPException(status_code=413, detail=f"Video exceeds the {limit // (1024 * 1024)} MB upload limit.")
                if len(head) < 64:
                    head += chunk[: 64 - len(head)]
                handle.write(chunk)
        container = sniff_container(head)
        if container is None:
            raise unsupported("Upload an MP4, MOV or WebM video.")
        try:
            from backend.app.services import video_analysis  # ML agent module, imported lazily
        except ImportError as exc:
            raise problem(503, "model_unavailable", "Video analysis is not installed on this server.") from exc
        allowed_containers = set(getattr(video_analysis, "ALLOWED_CONTAINERS", ALLOWED_CONTAINERS_FALLBACK))
        allowed_codecs = set(getattr(video_analysis, "ALLOWED_CODECS", ALLOWED_CODECS_FALLBACK))
        try:
            probe = await asyncio.wait_for(run_in_threadpool(video_analysis.probe_video, temp_path), timeout=PROBE_TIMEOUT_S)
        except asyncio.TimeoutError as exc:
            raise unsupported("The video could not be read in time.") from exc
        if probe.get("container") not in allowed_containers or probe.get("codec") not in allowed_codecs or not probe.get("ok"):
            if probe.get("container") in allowed_containers and probe.get("codec") in allowed_codecs:
                raise unsupported(f"The video could not be read: {probe.get('reason') or 'unreadable'}.")
            raise unsupported("Unsupported video container or codec. Use MP4/MOV/WebM with H.264, HEVC, VP8, VP9 or AV1.")
        duration, width, height, fps = probe.get("duration_s"), probe.get("width"), probe.get("height"), probe.get("fps")
        if duration is None or duration < MIN_SECONDS or duration > max_seconds():
            raise HTTPException(status_code=422, detail=f"Video must be between {MIN_SECONDS:g} and {max_seconds():g} seconds long.")
        if width is None or height is None or max(width, height) > MAX_WIDTH or min(width, height) > MAX_HEIGHT:
            raise HTTPException(status_code=422, detail="Video resolution must be at most 3840×2160.")
        if fps is not None and fps > MAX_FPS + 0.5:  # tolerance for 59.94/60.0x container rates
            raise HTTPException(status_code=422, detail="Video frame rate must be at most 60 fps.")
        stored_path = directory / f"{analysis_id}.{probe['container']}"
        temp_path.replace(stored_path)
        storage.persist(stored_path, f"video/{probe['container']}")  # no-op unless AGRIGUARDIAN_STORAGE=blob
    except BaseException:
        temp_path.unlink(missing_ok=True)
        if stored_path is not None:
            storage.discard(stored_path)
        raise

    now = order_service.utcnow()
    analysis = Analysis(
        id=analysis_id, owner_id=user.id, field_id=field_id, crop_cycle_id=crop_cycle_id, analysis_type="video_disease_detection",
        media_type="video", video_path=drone_jobs.relative_path(stored_path), image_path=None,
        crop_name=crop_cycle.crop_name if crop_cycle else None, status="pending", notes=notes,
    )
    job = BackgroundJob(id=uuid4(), owner_id=user.id, job_type=drone_jobs.VIDEO_JOB, status="QUEUED",
                        payload={"analysis_id": str(analysis_id)}, queued_at=now, updated_at=now)
    db.add(analysis)
    db.add(job)
    write_audit(db, actor_id=user.id, event_type="video_analysis.queued", resource_type="analysis", resource_id=analysis_id,
                details={"job_id": str(job.id), "duration_s": duration, "container": probe["container"], "codec": probe["codec"]})
    try:
        db.commit()
    except Exception:
        storage.discard(stored_path)
        raise
    if runtime.is_vercel():
        # No long-lived drone worker on Vercel: start the job now; the scheduled job run is the fallback.
        runtime.run_after_response(background_tasks, drone_jobs.run_video_job, job.id)
    return {"analysis_id": str(analysis_id), "job_id": str(job.id), "status": "QUEUED", "media_type": "video"}


@router.get("/{analysis_id}", response_model=VideoAnalysisResponse)
def get_video_analysis(analysis_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    record = db.scalar(select(Analysis).where(Analysis.id == analysis_id, Analysis.owner_id == user.id))
    if record is None:
        raise HTTPException(status_code=404, detail="Analysis not found")
    return record
