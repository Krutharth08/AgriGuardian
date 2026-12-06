from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FeedbackCreate(BaseModel):
    analysis_id: UUID
    verdict: Literal["CORRECT", "INCORRECT", "NOT_SURE"]
    expected_condition: str | None = Field(default=None, max_length=150)
    notes: str | None = Field(default=None, max_length=5000)

    @model_validator(mode="after")
    def incorrect_requires_condition(self):
        if self.verdict == "INCORRECT" and not (self.expected_condition or "").strip():
            raise ValueError("expected_condition is required when the result is incorrect")
        return self


class FeedbackReview(BaseModel):
    decision: Literal["CONFIRMED", "CORRECTED", "REJECTED"]
    verified_condition: str | None = Field(default=None, max_length=150)
    review_notes: str | None = Field(default=None, max_length=5000)

    @model_validator(mode="after")
    def correction_requires_label(self):
        if self.decision == "CORRECTED" and not (self.verified_condition or "").strip():
            raise ValueError("verified_condition is required for a corrected review")
        return self


class FeedbackResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    analysis_id: UUID
    verdict: str
    expected_condition: str | None
    notes: str | None
    review_status: str
    verified_condition: str | None
    review_notes: str | None
    reviewed_at: datetime | None
    created_at: datetime
