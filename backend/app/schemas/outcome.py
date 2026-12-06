from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class OutcomeCreate(BaseModel):
    action_id: UUID
    outcome_date: date
    outcome: str = Field(min_length=1, max_length=5000)
    notes: str | None = Field(default=None, max_length=5000)

    @model_validator(mode="after")
    def outcome_must_contain_text(self):
        if not self.outcome.strip():
            raise ValueError("Outcome cannot be blank")
        return self


class OutcomeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    action_id: UUID
    outcome_date: date
    outcome: str
    notes: str | None
    created_at: datetime
