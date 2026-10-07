from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class AnalysisResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    field_id: UUID
    crop_cycle_id: UUID | None

    analysis_type: str

    image_path: str | None
    crop_name: str | None

    disease_name: str | None
    confidence: float | None

    severity: str | None
    risk_score: float | None

    status: str

    model_name: str | None
    model_version: str | None

    created_at: datetime


class LiveAnalysisResponse(BaseModel):
    analysis_id: UUID
    status: str
    health_status: str | None
    health_confidence: float | None = None
    condition: str | None
    confidence: float | None
    top_predictions: list[dict[str, str | float]]
    model: dict[str, str]
    inference_ms: float | None
    abstained: bool = False
