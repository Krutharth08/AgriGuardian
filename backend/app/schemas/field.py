from datetime import datetime
from uuid import UUID

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field as SchemaField, field_validator, model_validator

from backend.app.schemas.common import OptionalText, RequiredText, blank_to_none


class BoundaryPolygon(BaseModel):
    type: Literal["Polygon"]
    coordinates: list[list[tuple[float, float]]]

    @model_validator(mode="after")
    def validate_rings(self):
        if not self.coordinates:
            raise ValueError("Boundary polygon requires at least one ring")
        if len(self.coordinates) > 50:
            raise ValueError("Boundary polygon has too many rings")
        for ring in self.coordinates:
            if len(ring) < 4 or ring[0] != ring[-1]:
                raise ValueError("Every polygon ring must contain at least four points and be closed")
            if len(ring) > 10000:
                raise ValueError("Boundary ring has too many points")
            if len(set(ring[:-1])) < 3:
                raise ValueError("Every polygon ring needs at least three distinct points")
            for longitude, latitude in ring:
                if not -180 <= longitude <= 180 or not -90 <= latitude <= 90:
                    raise ValueError("Boundary coordinates must use longitude/latitude in EPSG:4326")
        return self


class FieldCreate(BaseModel):
    farm_id: UUID
    name: RequiredText(150)
    area_hectares: float | None = SchemaField(default=None, gt=0)
    latitude: float | None = SchemaField(default=None, ge=-90, le=90)
    longitude: float | None = SchemaField(default=None, ge=-180, le=180)
    soil_type: OptionalText(100) | None = None
    boundary: BoundaryPolygon | None = None

    _soil_type = field_validator("soil_type")(lambda value: blank_to_none(value))

    @model_validator(mode="after")
    def require_area_without_polygon(self):
        if self.boundary is None and self.area_hectares is None:
            raise ValueError("area_hectares is required when no boundary polygon is provided")
        return self


class FieldUpdate(BaseModel):
    farm_id: UUID | None = None
    name: RequiredText(150) | None = None
    area_hectares: float | None = SchemaField(default=None, gt=0)
    latitude: float | None = SchemaField(default=None, ge=-90, le=90)
    longitude: float | None = SchemaField(default=None, ge=-180, le=180)
    soil_type: OptionalText(100) | None = None
    boundary: BoundaryPolygon | None = None
    archived: bool | None = None

    _soil_type = field_validator("soil_type")(lambda value: blank_to_none(value))

    @model_validator(mode="after")
    def reject_null_required_values(self):
        for name in ("farm_id", "name", "area_hectares", "archived"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        if "boundary" in self.model_fields_set and self.boundary is None and "area_hectares" not in self.model_fields_set:
            raise ValueError("area_hectares is required when removing a boundary polygon")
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
    boundary: BoundaryPolygon | None
    archived_at: datetime | None = None
    created_at: datetime
