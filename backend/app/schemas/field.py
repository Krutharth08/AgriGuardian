from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field as SchemaField, model_validator


class FieldCreate(BaseModel):
    farm_id: UUID
    name: str
    area_hectares: float = SchemaField(gt=0)
    latitude: float | None = SchemaField(default=None, ge=-90, le=90)
    longitude: float | None = SchemaField(default=None, ge=-180, le=180)
    soil_type: str | None = None


class FieldUpdate(BaseModel):
    farm_id: UUID | None = None
    name: str | None = None
    area_hectares: float | None = SchemaField(default=None, gt=0)
    latitude: float | None = SchemaField(default=None, ge=-90, le=90)
    longitude: float | None = SchemaField(default=None, ge=-180, le=180)
    soil_type: str | None = None

    @model_validator(mode="after")
    def reject_null_required_values(self):
        for name in ("farm_id", "name", "area_hectares"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class FieldResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    farm_id: UUID
    name: str
    area_hectares: float
    latitude: float | None
    longitude: float | None
    soil_type: str | None
    created_at: datetime