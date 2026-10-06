from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class CropCycleCreate(BaseModel):
    crop_name: str
    variety: str | None = None
    season: str
    sowing_date: date | None = None
    expected_harvest_date: date | None = None
    actual_harvest_date: date | None = None
    status: str = "active"


class CropCycleUpdate(BaseModel):
    crop_name: str | None = None
    variety: str | None = None
    season: str | None = None
    sowing_date: date | None = None
    expected_harvest_date: date | None = None
    actual_harvest_date: date | None = None
    status: str | None = None


class CropCycleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    field_id: UUID
    crop_name: str
    variety: str | None
    season: str
    sowing_date: date | None
    expected_harvest_date: date | None
    actual_harvest_date: date | None
    status: str
    created_at: datetime