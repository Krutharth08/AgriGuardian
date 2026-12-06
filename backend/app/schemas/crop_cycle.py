from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.schemas.common import OptionalText, RequiredText, blank_to_none, reject_nulls


Irrigation = Literal["rainfed", "canal", "borewell", "drip", "sprinkler", "other"]
# Upper bounds only stop absurd input from overflowing the NUMERIC columns; they are not agronomic limits.
AreaHa = Annotated[float, Field(gt=0, le=100000)]
NonNegativeKg = Annotated[float, Field(ge=0, le=1_000_000_000)]
NonNegativeInr = Annotated[float, Field(ge=0, le=999_999_999_999)]  # REVIEW Q-04: NUMERIC(14,2) holds < 10^12
DETAIL_TEXT_FIELDS = ("seed_source", "previous_crop", "notes")


class CropRecordDetails(BaseModel):
    """Optional crop record fields (docs/farm_planning/SPEC.md section 2)."""

    sown_area_ha: AreaHa | None = None
    seed_quantity_kg: NonNegativeKg | None = None
    seed_source: OptionalText(120) | None = None
    seed_cost_inr: NonNegativeInr | None = None
    irrigation: Irrigation | None = None
    previous_crop: OptionalText(100) | None = None
    input_costs_inr: NonNegativeInr | None = None
    actual_yield_kg: NonNegativeKg | None = None
    notes: OptionalText(2000) | None = None

    _detail_text = field_validator(*DETAIL_TEXT_FIELDS)(lambda value: blank_to_none(value))


def _check_dates(sowing: date | None, expected: date | None, actual: date | None) -> None:
    if sowing and expected and expected < sowing:
        raise ValueError("expected_harvest_date cannot be before sowing_date")
    if sowing and actual and actual < sowing:
        raise ValueError("actual_harvest_date cannot be before sowing_date")


class CropCycleCreate(CropRecordDetails):
    crop_name: RequiredText(100)
    growth_stage: RequiredText(80) = "not_recorded"
    variety: OptionalText(150) | None = None
    season: RequiredText(50)
    sowing_date: date | None = None
    expected_harvest_date: date | None = None
    actual_harvest_date: date | None = None
    status: Literal["PLANNED", "ACTIVE", "HARVESTED", "CANCELLED"] = "ACTIVE"

    _variety = field_validator("variety")(lambda value: blank_to_none(value))

    @model_validator(mode="after")
    def validate_dates(self):
        _check_dates(self.sowing_date, self.expected_harvest_date, self.actual_harvest_date)
        return self


class CropCycleUpdate(CropRecordDetails):
    crop_name: RequiredText(100) | None = None
    growth_stage: RequiredText(80) | None = None
    variety: OptionalText(150) | None = None
    season: RequiredText(50) | None = None
    sowing_date: date | None = None
    expected_harvest_date: date | None = None
    actual_harvest_date: date | None = None
    status: Literal["PLANNED", "ACTIVE", "HARVESTED", "CANCELLED"] | None = None

    _variety = field_validator("variety")(lambda value: blank_to_none(value))

    @model_validator(mode="after")
    def reject_null_required_values(self):
        reject_nulls(self, ("crop_name", "growth_stage", "season", "status"))
        return self


class CropCycleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    field_id: UUID
    crop_name: str
    growth_stage: str
    variety: str | None
    season: str
    sowing_date: date | None
    expected_harvest_date: date | None
    actual_harvest_date: date | None
    status: str
    created_at: datetime
    sown_area_ha: float | None = None
    seed_quantity_kg: float | None = None
    seed_source: str | None = None
    seed_cost_inr: float | None = None
    irrigation: str | None = None
    previous_crop: str | None = None
    input_costs_inr: float | None = None
    actual_yield_kg: float | None = None
    notes: str | None = None
