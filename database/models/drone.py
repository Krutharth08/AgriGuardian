"""ORM models for the drone spraying feature (spec docs/drone/PRODUCT_SPEC.md §D).

Every index and constraint declared here is created by migration
d5a2c8f4b911 with the same name, so `alembic check` reports no drift.
"""
from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base
from database.geometry import Point4326, Polygon4326


ORDER_STATUSES = (
    "AWAITING_STORE",
    "NO_STORE_AVAILABLE",
    "AWAITING_OPERATOR",
    "NO_OPERATOR_AVAILABLE",
    "OPERATOR_ASSIGNED",
    "SPRAY_PLAN_APPROVED",
    "CHEMICAL_LOADED",
    "IN_FLIGHT",
    "FLIGHT_COMPLETED",
    "CLOSED",
    "CANCELLED",
)
OPEN_ORDER_EXCLUDED = ("CLOSED", "CANCELLED")
VERIFICATION_STATUSES = ("PENDING", "VERIFIED", "REJECTED")
OFFER_STATUSES = ("OFFERED", "ACCEPTED", "DECLINED", "EXPIRED", "WITHDRAWN")
MISSION_STATUSES = ("DRAFT", "APPROVED", "IN_FLIGHT", "COMPLETED", "ABORTED", "SUPERSEDED")
SPOT_MAP_STATUSES = ("queued", "running", "ok", "abstained", "model_unavailable", "failed")
SPRAY_CELL_SOURCES = ("aerial_model", "aerial_model_edited", "operator_manual", "full_field")


def _in(column: str, values) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


class StoreProfile(Base):
    __tablename__ = "store_profiles"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_store_profiles_user_id"),
        CheckConstraint("service_radius_km >= 1 AND service_radius_km <= 100", name="ck_store_profiles_radius"),
        CheckConstraint(_in("verification_status", VERIFICATION_STATUSES), name="ck_store_profiles_verification_status"),
        Index("ix_store_profiles_location_gist", "location", postgresql_using="gist"),
        Index("ix_store_profiles_verification_status", "verification_status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    business_name: Mapped[str] = mapped_column(String(150), nullable=False)
    licence_number: Mapped[str] = mapped_column(String(80), nullable=False)
    licence_issuing_authority: Mapped[str] = mapped_column(String(150), nullable=False)
    licence_valid_until: Mapped[date] = mapped_column(Date, nullable=False)
    contact_phone: Mapped[str] = mapped_column(String(32), nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    district: Mapped[str] = mapped_column(String(100), nullable=False)
    state: Mapped[str] = mapped_column(String(100), nullable=False)
    location: Mapped[dict] = mapped_column(Point4326(), nullable=False)
    service_radius_km: Mapped[float] = mapped_column(Float, nullable=False, default=25.0, server_default="25")
    verification_status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING", server_default="PENDING")
    verification_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class StoreStock(Base):
    __tablename__ = "store_stock"
    __table_args__ = (
        UniqueConstraint("store_id", "product_key", name="uq_store_stock_store_product"),
        Index("ix_store_stock_product_in_stock", "product_key", "in_stock"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    store_id: Mapped[UUID] = mapped_column(ForeignKey("store_profiles.id", ondelete="CASCADE"), nullable=False)
    product_key: Mapped[str] = mapped_column(String(120), nullable=False)
    in_stock: Mapped[bool] = mapped_column(Boolean, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class OperatorProfile(Base):
    __tablename__ = "operator_profiles"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_operator_profiles_user_id"),
        CheckConstraint("service_radius_km >= 1 AND service_radius_km <= 200", name="ck_operator_profiles_radius"),
        CheckConstraint(_in("verification_status", VERIFICATION_STATUSES), name="ck_operator_profiles_verification_status"),
        Index("ix_operator_profiles_base_location_gist", "base_location", postgresql_using="gist"),
        Index("ix_operator_profiles_verification_status", "verification_status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    rpc_number: Mapped[str] = mapped_column(String(80), nullable=False)
    rpc_category: Mapped[str | None] = mapped_column(String(40), nullable=True)
    rpc_valid_until: Mapped[date] = mapped_column(Date, nullable=False)
    rpto_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    contact_phone: Mapped[str] = mapped_column(String(32), nullable=False)
    base_location: Mapped[dict] = mapped_column(Point4326(), nullable=False)
    service_radius_km: Mapped[float] = mapped_column(Float, nullable=False, default=50.0, server_default="50")
    verification_status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING", server_default="PENDING")
    verification_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Drone(Base):
    __tablename__ = "drones"
    __table_args__ = (
        UniqueConstraint("uin", name="uq_drones_uin"),
        CheckConstraint("autopilot IN ('px4', 'ardupilot')", name="ck_drones_autopilot"),
        CheckConstraint("tank_capacity_l > 0", name="ck_drones_tank_capacity"),
        CheckConstraint("spray_swath_m >= 1 AND spray_swath_m <= 15", name="ck_drones_spray_swath"),
        CheckConstraint(_in("verification_status", VERIFICATION_STATUSES), name="ck_drones_verification_status"),
        Index("ix_drones_operator_id", "operator_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    operator_id: Mapped[UUID] = mapped_column(ForeignKey("operator_profiles.id", ondelete="CASCADE"), nullable=False)
    uin: Mapped[str] = mapped_column(String(40), nullable=False)
    make_model: Mapped[str] = mapped_column(String(150), nullable=False)
    type_certificate_number: Mapped[str | None] = mapped_column(String(80), nullable=True)
    autopilot: Mapped[str] = mapped_column(String(12), nullable=False)
    tank_capacity_l: Mapped[float] = mapped_column(Float, nullable=False)
    spray_swath_m: Mapped[float] = mapped_column(Float, nullable=False)
    max_flow_l_per_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    spray_actuator: Mapped[dict] = mapped_column(JSON, nullable=False)
    camera: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    verification_status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING", server_default="PENDING")
    verification_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TreatmentOrder(Base):
    __tablename__ = "treatment_orders"
    __table_args__ = (
        CheckConstraint(_in("status", ORDER_STATUSES), name="ck_treatment_orders_status"),
        CheckConstraint("search_radius_km > 0 AND search_radius_km <= 100", name="ck_treatment_orders_radius"),
        Index("ix_treatment_orders_farmer_id", "farmer_id"),
        Index("ix_treatment_orders_field_id", "field_id"),
        Index("ix_treatment_orders_product_key", "product_key"),
        Index("ix_treatment_orders_status", "status"),
        Index("ix_treatment_orders_store_id", "store_id"),
        Index("ix_treatment_orders_operator_id", "operator_id"),
        Index(
            "ux_orders_open_field_product", "field_id", "product_key", unique=True,
            postgresql_where=text("status NOT IN ('CLOSED', 'CANCELLED')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    farmer_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    field_id: Mapped[UUID] = mapped_column(ForeignKey("fields.id"), nullable=False)
    crop_cycle_id: Mapped[UUID | None] = mapped_column(ForeignKey("crop_cycles.id"), nullable=True)
    analysis_id: Mapped[UUID] = mapped_column(ForeignKey("analyses.id"), nullable=False)
    crop_name: Mapped[str] = mapped_column(String(100), nullable=False)
    target_condition: Mapped[str] = mapped_column(String(150), nullable=False)
    product_key: Mapped[str] = mapped_column(String(120), nullable=False)
    recommendation_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    field_area_ha: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    search_radius_km: Mapped[float] = mapped_column(Float, nullable=False, default=25.0, server_default="25")
    store_id: Mapped[UUID | None] = mapped_column(ForeignKey("store_profiles.id"), nullable=True)
    operator_id: Mapped[UUID | None] = mapped_column(ForeignKey("operator_profiles.id"), nullable=True)
    drone_id: Mapped[UUID | None] = mapped_column(ForeignKey("drones.id"), nullable=True)
    farmer_ack_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OrderOffer(Base):
    __tablename__ = "order_offers"
    __table_args__ = (
        CheckConstraint("party_type IN ('store', 'operator')", name="ck_order_offers_party_type"),
        CheckConstraint(_in("status", OFFER_STATUSES), name="ck_order_offers_status"),
        CheckConstraint(
            "(party_type = 'store' AND store_id IS NOT NULL AND operator_id IS NULL) OR "
            "(party_type = 'operator' AND operator_id IS NOT NULL AND store_id IS NULL)",
            name="ck_order_offers_party_match",
        ),
        Index("ix_order_offers_order_id", "order_id"),
        Index("ix_order_offers_store_status", "store_id", "status"),
        Index("ix_order_offers_operator_status", "operator_id", "status"),
        Index("ix_order_offers_status_expires", "status", "expires_at"),
        Index(
            "ux_order_offers_one_open", "order_id", "party_type", unique=True,
            postgresql_where=text("status = 'OFFERED'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("treatment_orders.id", ondelete="CASCADE"), nullable=False)
    party_type: Mapped[str] = mapped_column(String(10), nullable=False)
    store_id: Mapped[UUID | None] = mapped_column(ForeignKey("store_profiles.id"), nullable=True)
    operator_id: Mapped[UUID | None] = mapped_column(ForeignKey("operator_profiles.id"), nullable=True)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    distance_m: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    offered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decline_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)


class OrderStatusHistory(Base):
    __tablename__ = "order_status_history"
    __table_args__ = (
        Index("ix_order_status_history_order_id", "order_id"),
        Index("ix_order_status_history_created_at", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("treatment_orders.id", ondelete="CASCADE"), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    to_status: Mapped[str] = mapped_column(String(30), nullable=False)
    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    actor_role: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ChemicalLoad(Base):
    __tablename__ = "chemical_loads"
    __table_args__ = (
        UniqueConstraint("order_id", name="uq_chemical_loads_order_id"),
        CheckConstraint("quantity_value > 0", name="ck_chemical_loads_quantity"),
        CheckConstraint("quantity_unit IN ('L', 'mL', 'kg', 'g')", name="ck_chemical_loads_unit"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("treatment_orders.id"), nullable=False)
    store_id: Mapped[UUID] = mapped_column(ForeignKey("store_profiles.id"), nullable=False)
    drone_id: Mapped[UUID] = mapped_column(ForeignKey("drones.id"), nullable=False)
    product_key: Mapped[str] = mapped_column(String(120), nullable=False)
    batch_number: Mapped[str] = mapped_column(String(80), nullable=False)
    quantity_value: Mapped[float] = mapped_column(Float, nullable=False)
    quantity_unit: Mapped[str] = mapped_column(String(8), nullable=False)
    manufacture_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expiry_date: Mapped[date] = mapped_column(Date, nullable=False)
    confirmed_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DroneMission(Base):
    __tablename__ = "drone_missions"
    __table_args__ = (
        CheckConstraint("mission_type IN ('survey', 'spray')", name="ck_drone_missions_type"),
        CheckConstraint(_in("status", MISSION_STATUSES), name="ck_drone_missions_status"),
        CheckConstraint("autopilot IN ('px4', 'ardupilot')", name="ck_drone_missions_autopilot"),
        CheckConstraint(
            "spray_cell_source IS NULL OR " + _in("spray_cell_source", SPRAY_CELL_SOURCES),
            name="ck_drone_missions_spray_cell_source",
        ),
        Index("ix_drone_missions_order_id", "order_id"),
        Index("ix_drone_missions_order_type_status", "order_id", "mission_type", "status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("treatment_orders.id"), nullable=False)
    mission_type: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    autopilot: Mapped[str] = mapped_column(String(12), nullable=False)
    params: Mapped[dict] = mapped_column(JSON, nullable=False)
    spray_cell_source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # spot_maps also references drone_missions, so this side is added after both tables exist.
    spot_map_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("spot_maps.id", use_alter=True, name="fk_drone_missions_spot_map_id"), nullable=True
    )
    plan_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    plan_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    geofence: Mapped[dict] = mapped_column(Polygon4326(), nullable=False)
    waypoint_count: Mapped[int] = mapped_column(Integer, nullable=False)
    spray_area_ha: Mapped[float | None] = mapped_column(Float, nullable=True)
    est_distance_m: Mapped[float] = mapped_column(Float, nullable=False)
    est_duration_s: Mapped[float] = mapped_column(Float, nullable=False)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    approved_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_plan_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SurveyImage(Base):
    __tablename__ = "survey_images"
    __table_args__ = (
        UniqueConstraint("mission_id", "sha256", name="uq_survey_images_mission_sha256"),
        Index("ix_survey_images_mission_id", "mission_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    mission_id: Mapped[UUID] = mapped_column(ForeignKey("drone_missions.id", ondelete="CASCADE"), nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lon: Mapped[float] = mapped_column(Float, nullable=False)
    alt_agl_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    yaw_deg: Mapped[float | None] = mapped_column(Float, nullable=True)
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    width_px: Mapped[int] = mapped_column(Integer, nullable=False)
    height_px: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SpotMap(Base):
    __tablename__ = "spot_maps"
    __table_args__ = (
        CheckConstraint(_in("status", SPOT_MAP_STATUSES), name="ck_spot_maps_status"),
        Index("ix_spot_maps_survey_mission_id", "survey_mission_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    survey_mission_id: Mapped[UUID] = mapped_column(ForeignKey("drone_missions.id"), nullable=False)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("treatment_orders.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    grid_m: Mapped[float] = mapped_column(Float, nullable=False)
    cells: Mapped[list | None] = mapped_column(JSON, nullable=True)
    operator_selection: Mapped[list | None] = mapped_column(JSON, nullable=True)
    selection_edited_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    model_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
    abstained_fraction: Mapped[float | None] = mapped_column(Float, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    job_id: Mapped[UUID | None] = mapped_column(ForeignKey("background_jobs.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PreflightCheck(Base):
    __tablename__ = "preflight_checks"
    __table_args__ = (
        CheckConstraint("result IN ('PASS', 'BLOCKED')", name="ck_preflight_checks_result"),
        Index("ix_preflight_checks_mission_id", "mission_id"),
        Index("ix_preflight_checks_created_at", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    mission_id: Mapped[UUID] = mapped_column(ForeignKey("drone_missions.id"), nullable=False)
    operator_id: Mapped[UUID] = mapped_column(ForeignKey("operator_profiles.id"), nullable=False)
    weather: Mapped[dict] = mapped_column(JSON, nullable=False)
    thresholds: Mapped[dict] = mapped_column(JSON, nullable=False)
    weather_ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    checklist: Mapped[dict] = mapped_column(JSON, nullable=False)
    result: Mapped[str] = mapped_column(String(8), nullable=False)
    blocked_reasons: Mapped[list] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MissionLog(Base):
    __tablename__ = "mission_logs"
    __table_args__ = (
        UniqueConstraint("mission_id", name="uq_mission_logs_mission_id"),
        CheckConstraint("outcome IN ('completed', 'aborted')", name="ck_mission_logs_outcome"),
        Index("ix_mission_logs_order_id", "order_id"),
        Index("ix_mission_logs_operator_id", "operator_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    mission_id: Mapped[UUID] = mapped_column(ForeignKey("drone_missions.id"), nullable=False)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("treatment_orders.id"), nullable=False)
    operator_id: Mapped[UUID] = mapped_column(ForeignKey("operator_profiles.id"), nullable=False)
    outcome: Mapped[str] = mapped_column(String(10), nullable=False)
    is_simulation: Mapped[bool] = mapped_column(Boolean, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    area_sprayed_ha: Mapped[float | None] = mapped_column(Float, nullable=True)
    spray_volume_l: Mapped[float | None] = mapped_column(Float, nullable=True)
    product_quantity_used: Mapped[float | None] = mapped_column(Float, nullable=True)
    product_quantity_unit: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # Snapshots are filled from the database; required (in code) for spray logs.
    product_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    product_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    active_ingredient: Mapped[str | None] = mapped_column(String(200), nullable=True)
    cib_rc_registration_no: Mapped[str | None] = mapped_column(String(80), nullable=True)
    batch_number: Mapped[str | None] = mapped_column(String(80), nullable=True)
    drone_uin: Mapped[str | None] = mapped_column(String(40), nullable=True)
    operator_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    rpc_number: Mapped[str | None] = mapped_column(String(80), nullable=True)
    store_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    store_licence_number: Mapped[str | None] = mapped_column(String(80), nullable=True)
    preflight_id: Mapped[UUID | None] = mapped_column(ForeignKey("preflight_checks.id"), nullable=True)
    telemetry_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class OrderFeedback(Base):
    __tablename__ = "order_feedback"
    __table_args__ = (
        UniqueConstraint("order_id", name="uq_order_feedback_order_id"),
        CheckConstraint("rating >= 1 AND rating <= 5", name="ck_order_feedback_rating"),
        CheckConstraint("efficacy IN ('improved', 'no_change', 'worse', 'too_early')", name="ck_order_feedback_efficacy"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("treatment_orders.id"), nullable=False)
    farmer_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    rating: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    efficacy: Mapped[str] = mapped_column(String(20), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    follow_up_analysis_id: Mapped[UUID | None] = mapped_column(ForeignKey("analyses.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"
    __table_args__ = (
        UniqueConstraint("endpoint", name="uq_push_subscriptions_endpoint"),
        Index("ix_push_subscriptions_user_id", "user_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    p256dh: Mapped[str] = mapped_column(String(200), nullable=False)
    auth: Mapped[str] = mapped_column(String(100), nullable=False)
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
