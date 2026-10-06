from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class FarmCreate(BaseModel):
    name: str
    owner_name: str
    state: str
    district: str
    village: str | None = None


class FarmUpdate(BaseModel):
    name: str | None = None
    owner_name: str | None = None
    state: str | None = None
    district: str | None = None
    village: str | None = None


class FarmResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    owner_name: str
    state: str
    district: str
    village: str | None
    created_at: datetime