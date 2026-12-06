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
    job_id: UUID
    status: str
    health_status: str | None
    health_confidence: float | None = None
    condition: str | None
    confidence: float | None
    top_predictions: list[dict[str, str | float]]
    model: dict[str, str]
    inference_ms: float | None
    abstained: bool = False
    condition_classifier_used: bool = False


class AnalysisRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    field_id: UUID | None
    crop_cycle_id: UUID | None
    previous_analysis_id: UUID | None
    crop_name: str | None
    status: str
    health_status: str | None
    health_confidence: float | None
    disease_name: str | None
    confidence: float | None
    condition_classifier_used: bool
    abstained: bool
    top_predictions: list[dict] | None
    model_name: str | None
    model_version: str | None
    device: str | None
    inference_ms: float | None
    notes: str | None = None
    crop_check: dict | None = None
    failure_reason: str | None = None
    created_at: datetime
