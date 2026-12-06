from io import BytesIO
import os
from pathlib import Path
from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    status,
)
from PIL import Image, UnidentifiedImageError
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.core.ownership import ensure_field_active, get_owned_field_or_404
from backend.app.schemas.analysis import AnalysisRecordResponse, LiveAnalysisResponse
from backend.app.services.ai_inference import service as ai_inference_service
from backend.app.services import runtime, storage
from backend.app.services.audit import write_audit
from backend.app.services.job_runner import run_analysis_job
from database.models import Analysis, BackgroundJob, CropCycle


router = APIRouter(
    prefix="/analysis",
    tags=["AI Analysis"],
)
live_router = APIRouter(prefix="/analyses", tags=["AI Analysis"])

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
MAX_NOTES_LENGTH = 5000
UPLOAD_DIR = Path(os.getenv("AGRIGUARDIAN_UPLOAD_DIR", str(Path(__file__).resolve().parents[4] / "uploads/analyses")))
IMAGE_SUFFIX_BY_FORMAT = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


@live_router.get("", response_model=list[AnalysisRecordResponse])
def list_live_analyses(
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    statement = select(Analysis).where(Analysis.owner_id == user.id).order_by(Analysis.created_at.desc()).limit(100)
    return db.scalars(statement).all()


@live_router.get("/{analysis_id}", response_model=AnalysisRecordResponse)
def get_live_analysis(
    analysis_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    record = db.scalar(select(Analysis).where(Analysis.id == analysis_id, Analysis.owner_id == user.id))
    if record is None:
        raise HTTPException(status_code=404, detail="Analysis not found")
    return record


@live_router.post("", response_model=LiveAnalysisResponse, status_code=status.HTTP_202_ACCEPTED)
async def create_live_analysis(
    background_tasks: BackgroundTasks,
    image: UploadFile = File(...),
    field_id: UUID | None = Form(None),
    crop_cycle_id: UUID | None = Form(None),
    previous_analysis_id: UUID | None = Form(None),
    notes: str | None = Form(None),
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    declared_content_type = (image.content_type or "").split(";", 1)[0].strip().lower()
    if not (declared_content_type.startswith("image/") or declared_content_type == "application/octet-stream"):
        raise HTTPException(status_code=400, detail="Upload a JPEG, PNG, or WEBP image.")
    notes = notes.strip() if notes else None
    if notes and len(notes) > MAX_NOTES_LENGTH:
        raise HTTPException(status_code=422, detail=f"Field notes must be {MAX_NOTES_LENGTH} characters or fewer.")

    field = get_owned_field_or_404(field_id, user.id, db) if field_id else None

    crop_cycle = db.get(CropCycle, crop_cycle_id) if crop_cycle_id else None
    if crop_cycle_id and crop_cycle is None:
        raise HTTPException(status_code=404, detail="Crop cycle not found")
    if crop_cycle is not None:
        crop_field = get_owned_field_or_404(crop_cycle.field_id, user.id, db)
        if field is None:
            field_id = crop_field.id
    if crop_cycle is not None and field_id is not None and crop_cycle.field_id != field_id:
        raise HTTPException(status_code=400, detail="Crop cycle does not belong to the specified field")
    if crop_cycle is not None and field_id is None:
        field_id = crop_cycle.field_id

    previous_analysis = None
    if previous_analysis_id is not None:
        previous_analysis = db.scalar(select(Analysis).where(Analysis.id == previous_analysis_id, Analysis.owner_id == user.id))
        if previous_analysis is None:
            raise HTTPException(status_code=404, detail="Previous analysis not found")
        if field_id is not None and previous_analysis.field_id != field_id:
            raise HTTPException(status_code=422, detail="Follow-up analysis must use the same field as the previous analysis")
        if field_id is None:
            field_id = previous_analysis.field_id

    if field_id is not None:
        ensure_field_active(get_owned_field_or_404(field_id, user.id, db), db)

    payload = await image.read(MAX_IMAGE_BYTES + 1)
    if len(payload) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Image exceeds the 10 MB upload limit.")
    try:
        with Image.open(BytesIO(payload)) as decoded:
            image_format = decoded.format
            width, height = decoded.size
            decoded.verify()
        if image_format not in IMAGE_SUFFIX_BY_FORMAT:
            raise HTTPException(status_code=400, detail="Detected image bytes are not JPEG, PNG, or WEBP.")
        # A small compressed file can declare an enormous canvas. Reject it
        # before decoding so it cannot exhaust memory in the API or worker.
        if width * height > MAX_IMAGE_PIXELS:
            raise HTTPException(status_code=413, detail="Image dimensions are too large to analyze.")
        with Image.open(BytesIO(payload)) as decoded:
            decoded.load()
    except HTTPException:
        raise
    except Image.DecompressionBombError as exc:
        raise HTTPException(status_code=413, detail="Image dimensions are too large to analyze.") from exc
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid, decodable image.") from exc

    analysis_id = uuid4()
    # Multipart Content-Type comes from the browser and can be missing or stale.
    # The decoded file signature is authoritative for the stored format.
    suffix = IMAGE_SUFFIX_BY_FORMAT[image_format]
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    stored_path = UPLOAD_DIR / f"{analysis_id}{suffix}"
    stored_path.write_bytes(payload)
    storage.persist(stored_path, f"image/{image_format.lower()}")  # no-op unless AGRIGUARDIAN_STORAGE=blob
    try:
        relative_image_path = stored_path.resolve().relative_to(Path(__file__).resolve().parents[4]).as_posix()
    except ValueError:
        relative_image_path = str(stored_path.resolve())
    analysis = Analysis(
        id=analysis_id,
        owner_id=user.id,
        field_id=field_id,
        crop_cycle_id=crop_cycle_id,
        previous_analysis_id=previous_analysis_id,
        analysis_type="disease_detection",
        image_path=relative_image_path,
        crop_name=crop_cycle.crop_name if crop_cycle else None,
        status="pending",
        notes=notes,
    )
    now = datetime.now(timezone.utc)
    job = BackgroundJob(
        id=uuid4(), owner_id=user.id, job_type="AI_INFERENCE", status="QUEUED",
        payload={"analysis_id": str(analysis_id)}, queued_at=now, updated_at=now,
    )
    db.add(analysis)
    db.add(job)
    write_audit(db, actor_id=user.id, event_type="analysis.queued", resource_type="analysis", resource_id=analysis.id, details={"job_id": str(job.id)})
    db.commit()
    db.refresh(analysis)
    # Local: FastAPI background task (unchanged). Vercel: wait_until; the scheduled job run is the fallback.
    runtime.run_after_response(background_tasks, run_analysis_job, job.id)
    return LiveAnalysisResponse(
        analysis_id=analysis.id,
        job_id=job.id,
        status=job.status,
        health_status=None,
        health_confidence=None,
        condition=None,
        confidence=None,
        top_predictions=[],
        model={"name": "Health Gate + Condition Classifier", "version": "V2 + V2.1", "device": ai_inference_service.status.device},
        inference_ms=None,
        abstained=False,
        condition_classifier_used=False,
    )


@router.post(
    "/disease",
    status_code=status.HTTP_410_GONE,
)
def analyze_disease(
    user: AuthenticatedUser = Depends(get_current_user),
):
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="This legacy route did not run a model. Use POST /api/v1/analyses for the real Health Gate and Condition Classifier pipeline.",
    )
