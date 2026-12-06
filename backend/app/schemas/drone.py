"""Request schemas for the drone feature (spec §E). Responses are built by view helpers
in the route modules because their shape depends on the viewer (redaction, §I.3)."""
from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.schemas.common import OptionalText, RequiredText


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LatLon(Strict):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)

    def geojson(self) -> dict:
        return {"type": "Point", "coordinates": [self.lon, self.lat]}


Phone = Annotated[str, Field(min_length=6, max_length=32, pattern=r"^\+?[0-9][0-9 \-]{4,30}$")]


# ---------------------------------------------------------------- orders
class OrderCreate(Strict):
    analysis_id: UUID
    product_key: RequiredText(120)
    ack_ai_observation: bool
    ack_label_dose: bool
    search_radius_km: float | None = Field(default=None, gt=0, le=100)

    @model_validator(mode="after")
    def acknowledgements(self):
        if self.ack_ai_observation is not True or self.ack_label_dose is not True:
            raise ValueError("Both acknowledgements must be true.")
        return self


class CancelRequest(Strict):
    reason: RequiredText(1000)


class RetryMatchingRequest(Strict):
    search_radius_km: float | None = Field(default=None, gt=0, le=100)


class FeedbackCreate(Strict):
    rating: int = Field(ge=1, le=5)
    efficacy: Literal["improved", "no_change", "worse", "too_early"]
    comment: OptionalText(2000) | None = None
    follow_up_analysis_id: UUID | None = None


class ChemicalLoadCreate(Strict):
    drone_id: UUID
    batch_number: RequiredText(80)
    quantity_value: float = Field(gt=0, le=100000)
    quantity_unit: Literal["L", "mL", "kg", "g"]
    manufacture_date: date | None = None
    expiry_date: date
    expected_version: int | None = None


# ---------------------------------------------------------------- stores
class StoreRegister(Strict):
    business_name: RequiredText(150)
    licence_number: RequiredText(80)
    licence_issuing_authority: RequiredText(150)
    licence_valid_until: date
    contact_phone: Phone
    address: RequiredText(1000)
    district: RequiredText(100)
    state: RequiredText(100)
    location: LatLon
    service_radius_km: float = Field(default=25, ge=1, le=100)


class StoreUpdate(Strict):
    business_name: RequiredText(150) | None = None
    licence_number: RequiredText(80) | None = None
    licence_issuing_authority: RequiredText(150) | None = None
    licence_valid_until: date | None = None
    contact_phone: Phone | None = None
    address: RequiredText(1000) | None = None
    district: RequiredText(100) | None = None
    state: RequiredText(100) | None = None
    location: LatLon | None = None
    service_radius_km: float | None = Field(default=None, ge=1, le=100)


class StockItem(Strict):
    product_key: RequiredText(120)
    in_stock: bool


class StockUpdate(Strict):
    items: list[StockItem] = Field(max_length=500)


class DeclineRequest(Strict):
    reason: OptionalText(300) | None = None


# ---------------------------------------------------------------- operators & drones
class OperatorRegister(Strict):
    full_name: RequiredText(150)
    rpc_number: RequiredText(80)
    rpc_category: OptionalText(40) | None = None
    rpc_valid_until: date
    rpto_name: OptionalText(150) | None = None
    contact_phone: Phone
    base_location: LatLon
    service_radius_km: float = Field(default=50, ge=1, le=200)


class OperatorUpdate(Strict):
    full_name: RequiredText(150) | None = None
    rpc_number: RequiredText(80) | None = None
    rpc_category: OptionalText(40) | None = None
    rpc_valid_until: date | None = None
    rpto_name: OptionalText(150) | None = None
    contact_phone: Phone | None = None
    base_location: LatLon | None = None
    service_radius_km: float | None = Field(default=None, ge=1, le=200)


class ServoActuator(Strict):
    kind: Literal["servo"]
    channel: int = Field(ge=1, le=16)
    pwm_on: int = Field(ge=800, le=2200)
    pwm_off: int = Field(ge=800, le=2200)


class RelayActuator(Strict):
    kind: Literal["relay"]
    index: int = Field(ge=0, le=15)


class SetActuator(Strict):
    kind: Literal["actuator"]
    index: int = Field(ge=1, le=4)


SprayActuator = Annotated[ServoActuator | RelayActuator | SetActuator, Field(discriminator="kind")]


class Camera(Strict):
    hfov_deg: float = Field(ge=1, lt=180)
    image_width_px: int = Field(ge=64, le=20000)
    image_height_px: int = Field(ge=64, le=20000)


class DroneCreate(Strict):
    uin: RequiredText(40)
    make_model: RequiredText(150)
    type_certificate_number: OptionalText(80) | None = None
    autopilot: Literal["px4", "ardupilot"]
    tank_capacity_l: float = Field(gt=0, le=1000)
    spray_swath_m: float = Field(ge=1, le=15)
    max_flow_l_per_min: float | None = Field(default=None, gt=0, le=100)
    spray_actuator: SprayActuator
    camera: Camera | None = None

    @model_validator(mode="after")
    def actuator_matches_autopilot(self):
        _check_actuator(self.autopilot, self.spray_actuator)
        return self


class DroneUpdate(Strict):
    uin: RequiredText(40) | None = None
    make_model: RequiredText(150) | None = None
    type_certificate_number: OptionalText(80) | None = None
    autopilot: Literal["px4", "ardupilot"] | None = None
    tank_capacity_l: float | None = Field(default=None, gt=0, le=1000)
    spray_swath_m: float | None = Field(default=None, ge=1, le=15)
    max_flow_l_per_min: float | None = Field(default=None, gt=0, le=100)
    spray_actuator: SprayActuator | None = None
    camera: Camera | None = None


def _check_actuator(autopilot: str, actuator) -> None:
    kind = actuator.kind if hasattr(actuator, "kind") else actuator.get("kind")
    if autopilot == "px4" and kind != "actuator":
        raise ValueError("PX4 drones use spray_actuator kind 'actuator' (MAV_CMD_DO_SET_ACTUATOR).")
    if autopilot == "ardupilot" and kind not in ("servo", "relay"):
        raise ValueError("ArduPilot drones use spray_actuator kind 'servo' or 'relay'.")


class OperatorAccept(Strict):
    drone_id: UUID


# ---------------------------------------------------------------- admin
class VerificationDecision(Strict):
    decision: Literal["APPROVE", "REJECT", "SUSPEND", "REINSTATE"]
    note: RequiredText(2000)
    document_checked: bool = False

    @model_validator(mode="after")
    def approve_needs_document_check(self):
        if self.decision == "APPROVE":
            if not self.document_checked:
                raise ValueError("APPROVE requires document_checked=true.")
            if len(self.note) < 10:
                raise ValueError("APPROVE requires a note describing what was checked.")
        return self


# ---------------------------------------------------------------- missions
class SurveyMissionCreate(Strict):
    altitude_m: float = Field(default=30, ge=1, le=120)
    speed_mps: float = Field(default=5, ge=1, le=10)
    front_overlap: float = Field(default=0.75, ge=0, lt=0.95)
    side_overlap: float = Field(default=0.65, ge=0, lt=0.95)
    camera: Camera | None = None


class SprayMissionCreate(Strict):
    source: Literal["aerial_model", "operator_manual", "full_field"]
    spot_map_id: UUID | None = None
    altitude_m: float = Field(default=3, ge=1, le=120)
    speed_mps: float = Field(default=4, ge=1, le=10)
    swath_m: float | None = Field(default=None, ge=1, le=15)
    min_segment_m: float = Field(default=3, ge=0, le=50)


class MissionApprove(Strict):
    plan_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirm_reviewed: bool

    @field_validator("confirm_reviewed")
    @classmethod
    def must_confirm(cls, value):
        if value is not True:
            raise ValueError("confirm_reviewed must be true")
        return value


class SelectionUpdate(Strict):
    cell_ids: list[Annotated[str, Field(pattern=r"^r\d{1,5}c\d{1,5}$")]] = Field(max_length=100000)


class PreflightCreate(Strict):
    checklist: dict[str, bool]


class MissionStart(Strict):
    preflight_id: UUID


class MissionLogCreate(BaseModel):
    # Unknown keys (e.g. client-sent product/operator snapshots) are ignored: snapshots always come from the DB.
    model_config = ConfigDict(extra="ignore")

    outcome: Literal["completed", "aborted"]
    is_simulation: bool
    started_at: datetime
    ended_at: datetime
    area_sprayed_ha: float | None = Field(default=None, ge=0, le=10000)
    spray_volume_l: float | None = Field(default=None, ge=0, le=100000)
    product_quantity_used: float | None = Field(default=None, ge=0, le=100000)
    product_quantity_unit: Literal["L", "mL", "kg", "g"] | None = None
    notes: OptionalText(4000) | None = None

    @model_validator(mode="after")
    def times(self):
        if self.started_at.tzinfo is None or self.ended_at.tzinfo is None:
            raise ValueError("started_at and ended_at must include a timezone")
        if self.ended_at < self.started_at:
            raise ValueError("ended_at must not be before started_at")
        return self


class AbortRequest(Strict):
    is_simulation: bool = False
    started_at: datetime | None = None
    ended_at: datetime | None = None
    area_sprayed_ha: float | None = Field(default=None, ge=0, le=10000)
    spray_volume_l: float | None = Field(default=None, ge=0, le=100000)
    product_quantity_used: float | None = Field(default=None, ge=0, le=100000)
    product_quantity_unit: Literal["L", "mL", "kg", "g"] | None = None
    notes: OptionalText(4000) | None = None


class AdminAbortRequest(Strict):
    """QA-02: an administrator takes a stuck IN_FLIGHT mission out of flight. The reason is required and audited."""
    reason: RequiredText(1000)
    is_simulation: bool = False


class MarkReported(Strict):
    reported_on: date
    reference: OptionalText(200) | None = None


# ---------------------------------------------------------------- push
class PushKeys(Strict):
    p256dh: str = Field(min_length=10, max_length=200)
    auth: str = Field(min_length=8, max_length=100)


class PushSubscribe(Strict):
    endpoint: str = Field(min_length=10, max_length=2000)
    keys: PushKeys
