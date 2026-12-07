from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FeedbackCreate(BaseModel):
    analysis_id: UUID
    verdict: Literal["CORRECT", "INCORRECT", "NOT_SURE"]
    expected_condition: str | None = Field(default=None, max_length=150)
    # Which crop the farmer says is in the photo (optional; used to teach the crop identifier).
    expected_crop: str | None = Field(default=None, max_length=100)
    training_consent: bool = False
    notes: str | None = Field(default=None, max_length=5000)

    @model_validator(mode="after")
    def incorrect_requires_condition(self):
        if self.verdict == "INCORRECT" and not ((self.expected_condition or "").strip() or (self.expected_crop or "").strip()):
            raise ValueError("expected_condition or expected_crop is required when the result is incorrect")
        return self


class FeedbackReview(BaseModel):
    decision: Literal["CONFIRMED", "CORRECTED", "REJECTED"]
    verified_condition: str | None = Field(default=None, max_length=150)
    verified_crop: str | None = Field(default=None, max_length=100)
    review_notes: str | None = Field(default=None, max_length=5000)

    @model_validator(mode="after")
    def correction_requires_label(self):
        if self.decision == "CORRECTED" and not ((self.verified_condition or "").strip() or (self.verified_crop or "").strip()):
            raise ValueError("verified_condition or verified_crop is required for a corrected review")
        return self


class FeedbackResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    analysis_id: UUID
    verdict: str
    expected_condition: str | None
    expected_crop: str | None = None
    training_consent: bool = False
    notes: str | None
    review_status: str
    verified_condition: str | None
    verified_crop: str | None = None
    review_notes: str | None
    reviewed_at: datetime | None
    created_at: datetime
