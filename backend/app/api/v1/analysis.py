from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    status,
)
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.schemas.analysis import AnalysisResponse
from database.models import Analysis, CropCycle, Field


router = APIRouter(
    prefix="/analysis",
    tags=["AI Analysis"],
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