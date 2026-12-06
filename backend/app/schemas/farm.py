from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from backend.app.schemas.common import OptionalText, RequiredText, blank_to_none, reject_nulls


class FarmCreate(BaseModel):
    name: RequiredText(150)
    owner_name: RequiredText(150)
    state: RequiredText(100)
    district: RequiredText(100)
    village: OptionalText(150) | None = None

    _village = field_validator("village")(lambda value: blank_to_none(value))


class FarmUpdate(BaseModel):
    name: RequiredText(150) | None = None
    owner_name: RequiredText(150) | None = None
    state: RequiredText(100) | None = None
    district: RequiredText(100) | None = None
    village: OptionalText(150) | None = None
    archived: bool | None = None

    _village = field_validator("village")(lambda value: blank_to_none(value))

    @model_validator(mode="after")
    def reject_null_required_values(self):
        reject_nulls(self, ("name", "owner_name", "state", "district", "archived"))
        return self


class FarmResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    owner_name: str
    state: str
    district: str
    village: str | None
    archived_at: datetime | None = None
    created_at: datetime
