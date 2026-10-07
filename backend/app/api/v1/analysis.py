from io import BytesIO
import os
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    status,
)
from fastapi.concurrency import run_in_threadpool
from PIL import Image, UnidentifiedImageError
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.schemas.analysis import AnalysisResponse, LiveAnalysisResponse
from backend.app.services.ai_inference import service as ai_inference_service
from database.models import Analysis, CropCycle, Field


router = APIRouter(
    prefix="/analysis",
    tags=["AI Analysis"],
)
live_router = APIRouter(prefix="/analyses", tags=["AI Analysis"])

MAX_IMAGE_BYTES = 10 * 1024 * 1024
UPLOAD_DIR = Path(os.getenv("AGRIGUARDIAN_UPLOAD_DIR", str(Path(__file__).resolve().parents[4] / "uploads/analyses")))
IMAGE_SUFFIX_BY_FORMAT = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


@live_router.post("", response_model=LiveAnalysisResponse, status_code=status.HTTP_201_CREATED)
async def create_live_analysis(
    image: UploadFile = File(...),
    field_id: UUID | None = Form(None),
    crop_cycle_id: UUID | None = Form(None),
    notes: str | None = Form(None),
    db: Session = Depends(get_db),
):
    declared_content_type = (image.content_type or "").split(";", 1)[0].strip().lower()
    if not (declared_content_type.startswith("image/") or declared_content_type == "application/octet-stream"):
        raise HTTPException(status_code=400, detail="Upload a JPEG, PNG, or WEBP image.")

    field = db.get(Field, field_id) if field_id else None
    if field_id and field is None:
        raise HTTPException(status_code=404, detail="Field not found")

    crop_cycle = db.get(CropCycle, crop_cycle_id) if crop_cycle_id else None
    if crop_cycle_id and crop_cycle is None:
        raise HTTPException(status_code=404, detail="Crop cycle not found")
    if crop_cycle is not None and field_id is not None and crop_cycle.field_id != field_id:
        raise HTTPException(status_code=400, detail="Crop cycle does not belong to the specified field")
    if crop_cycle is not None and field_id is None:
        field_id = crop_cycle.field_id

    payload = await image.read(MAX_IMAGE_BYTES + 1)
    if len(payload) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Image exceeds the 10 MB upload limit.")
    try:
        with Image.open(BytesIO(payload)) as decoded:
            image_format = decoded.format
            decoded.verify()
        if image_format not in IMAGE_SUFFIX_BY_FORMAT:
            raise HTTPException(status_code=400, detail="Detected image bytes are not JPEG, PNG, or WEBP.")
        with Image.open(BytesIO(payload)) as decoded:
            decoded.load()
            rgb_image = decoded.convert("RGB")
    except HTTPException:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid, decodable image.") from exc

    analysis_id = uuid4()
    # Multipart Content-Type comes from the browser and can be missing or stale.
    # The decoded file signature is authoritative for the stored format.
    suffix = IMAGE_SUFFIX_BY_FORMAT[image_format]
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    stored_path = UPLOAD_DIR / f"{analysis_id}{suffix}"
    stored_path.write_bytes(payload)
    try:
        relative_image_path = stored_path.resolve().relative_to(Path(__file__).resolve().parents[4]).as_posix()
    except ValueError:
        relative_image_path = str(stored_path.resolve())
    analysis = Analysis(
        id=analysis_id,
        field_id=field_id,
        crop_cycle_id=crop_cycle_id,
        analysis_type="disease_detection",
        image_path=relative_image_path,
        crop_name=crop_cycle.crop_name if crop_cycle else None,
        status="pending",
        notes=notes,
    )
    db.add(analysis)
    db.commit()
    db.refresh(analysis)

    try:
        prediction = await run_in_threadpool(ai_inference_service.analyze, rgb_image)
        analysis.status = "completed"
        analysis.health_status = prediction["health_status"]
        analysis.disease_name = prediction["condition"]
        analysis.confidence = prediction["confidence"]
        analysis.top_predictions = prediction["top_predictions"]
        analysis.model_name = prediction["model_name"]
        analysis.model_version = prediction["model_version"]
        analysis.inference_ms = prediction["inference_ms"]
        analysis.error = None
        db.commit()
        db.refresh(analysis)
    except Exception as exc:
        db.rollback()
        analysis = db.get(Analysis, analysis_id)
        if analysis is not None:
            analysis.status = "failed"
            analysis.error = f"{type(exc).__name__}: {exc}"
            analysis.model_name = "EfficientNet-B0 + ConvNeXt-Tiny"
            analysis.model_version = "V2 + V2.1"
            db.commit()
        raise HTTPException(status_code=503, detail=f"Real model inference failed: {exc}") from exc

    return LiveAnalysisResponse(
        analysis_id=analysis.id,
        status=analysis.status,
        health_status=analysis.health_status,
        health_confidence=prediction["health_confidence"],
        condition=analysis.disease_name,
        confidence=analysis.confidence,
        top_predictions=analysis.top_predictions or [],
        model={"name": analysis.model_name or "unknown", "version": analysis.model_version or "unknown", "device": prediction["device"]},
        inference_ms=analysis.inference_ms,
        abstained=bool(prediction["abstained"]),
    )


@router.post(
    "/disease",
    response_model=AnalysisResponse,
    status_code=status.HTTP_201_CREATED,
)
async def analyze_disease(
    field_id: UUID = Form(...),
    crop_cycle_id: UUID | None = Form(None),
    image: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """
    Receive a crop image and create an AI disease-analysis record.

    The actual ML inference will be connected later through
    the AI inference service.
    """

    # ---------------------------------------------------------
    # 1. Validate field
    # ---------------------------------------------------------

    field = db.get(Field, field_id)

    if field is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Field not found",
        )

    # ---------------------------------------------------------
    # 2. Validate crop cycle if supplied
    # ---------------------------------------------------------

    if crop_cycle_id is not None:
        crop_cycle = db.get(CropCycle, crop_cycle_id)

        if crop_cycle is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Crop cycle not found",
            )

        if crop_cycle.field_id != field_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Crop cycle does not belong to the specified field",
            )

    # ---------------------------------------------------------
    # 3. Validate uploaded file
    # ---------------------------------------------------------

    if not image.content_type:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Image content type is missing",
        )

    if not image.content_type.startswith("image/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file must be an image",
        )

    # ---------------------------------------------------------
    # 4. Create analysis record
    # ---------------------------------------------------------

    analysis = Analysis(
        field_id=field_id,
        crop_cycle_id=crop_cycle_id,
        analysis_type="disease_detection",
        image_path=image.filename,
        status="pending",
        model_name=None,
        model_version=None,
    )

    db.add(analysis)
    db.commit()
    db.refresh(analysis)

    return analysis
