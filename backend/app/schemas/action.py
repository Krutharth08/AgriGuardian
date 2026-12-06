from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.schemas.common import reject_nulls


class ActionCreate(BaseModel):
    field_id: UUID | None = None
    crop_cycle_id: UUID | None = None
    action_type: str = Field(min_length=1, max_length=60)
    description: str = Field(min_length=1, max_length=5000)
    action_date: date
    responsible_person: str | None = Field(default=None, max_length=150)
    status: Literal["PLANNED", "IN_PROGRESS", "COMPLETED", "CANCELLED"] = "PLANNED"
    notes: str | None = Field(default=None, max_length=5000)

    @model_validator(mode="after")
    def trim_required_text(self):
        if not self.action_type.strip() or not self.description.strip():
            raise ValueError("Action type and description cannot be blank")
        return self


class ActionUpdate(BaseModel):
    action_type: str | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = Field(default=None, min_length=1, max_length=5000)
    action_date: date | None = None
    responsible_person: str | None = Field(default=None, max_length=150)
    status: Literal["PLANNED", "IN_PROGRESS", "COMPLETED", "CANCELLED"] | None = None
    notes: str | None = Field(default=None, max_length=5000)

    @model_validator(mode="after")
    def reject_null_required_values(self):
        # These columns are NOT NULL; an explicit null used to reach the
        # database (or call .strip() on None) and return a 500.
        reject_nulls(self, ("action_type", "description", "action_date", "status"))
        return self


class ActionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    field_id: UUID | None
    crop_cycle_id: UUID | None
    action_type: str
    description: str
    action_date: date
    responsible_person: str | None
    status: str
    notes: str | None
    safety_note: str | None
    created_at: datetime
    updated_at: datetime
