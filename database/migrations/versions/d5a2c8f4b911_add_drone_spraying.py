"""add drone spraying: stores, operators, drones, treatment orders, missions

Spec: docs/drone/PRODUCT_SPEC.md §D. Additive only. Upgrade creates the new
tables in FK order, adds three nullable/defaulted columns to analyses and seeds
one model_registry row. Downgrade removes exactly those objects (PostGIS stays).

Revision ID: d5a2c8f4b911
Revises: c3f8a1d6e2b7
Create Date: 2026-12-02 12:00:00.000000
"""
from datetime import datetime, timezone
from typing import Sequence, Union
from uuid import uuid4

from alembic import op
import sqlalchemy as sa

from database.geometry import Point4326, Polygon4326


revision: str = "d5a2c8f4b911"
down_revision: Union[str, Sequence[str], None] = "c3f8a1d6e2b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ORDER_STATUSES = (
    "AWAITING_STORE", "NO_STORE_AVAILABLE", "AWAITING_OPERATOR", "NO_OPERATOR_AVAILABLE", "OPERATOR_ASSIGNED",
    "SPRAY_PLAN_APPROVED", "CHEMICAL_LOADED", "IN_FLIGHT", "FLIGHT_COMPLETED", "CLOSED", "CANCELLED",
)
VERIFICATION = ("PENDING", "VERIFIED", "REJECTED")
OFFER_STATUSES = ("OFFERED", "ACCEPTED", "DECLINED", "EXPIRED", "WITHDRAWN")
MISSION_STATUSES = ("DRAFT", "APPROVED", "IN_FLIGHT", "COMPLETED", "ABORTED", "SUPERSEDED")
SPOT_MAP_STATUSES = ("queued", "running", "ok", "abstained", "model_unavailable", "failed")
SPRAY_CELL_SOURCES = ("aerial_model", "aerial_model_edited", "operator_manual", "full_field")

SEED_KEY = "aerial_spot_detector"


def _in(column, values):
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def _ts(name, nullable=False):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _verification_columns():
    return [
        sa.Column("verification_status", sa.String(length=20), server_default="PENDING", nullable=False),
        sa.Column("verification_note", sa.Text(), nullable=True),
        sa.Column("verified_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        _ts("verified_at", True),
        _ts("suspended_at", True),
        _ts("created_at"),
        _ts("updated_at"),
    ]


def upgrade() -> None:
    # analyses: video support (existing rows become media_type='image').
    op.add_column("analyses", sa.Column("media_type", sa.String(length=10), server_default="image", nullable=False))
    op.add_column("analyses", sa.Column("video_path", sa.Text(), nullable=True))
    op.add_column("analyses", sa.Column("frame_summary", sa.JSON(), nullable=True))

    op.create_table(
        "store_profiles",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("business_name", sa.String(length=150), nullable=False),
        sa.Column("licence_number", sa.String(length=80), nullable=False),
        sa.Column("licence_issuing_authority", sa.String(length=150), nullable=False),
        sa.Column("licence_valid_until", sa.Date(), nullable=False),
        sa.Column("contact_phone", sa.String(length=32), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column("district", sa.String(length=100), nullable=False),
        sa.Column("state", sa.String(length=100), nullable=False),
        sa.Column("location", Point4326(), nullable=False),
        sa.Column("service_radius_km", sa.Float(), server_default="25", nullable=False),
        *_verification_columns(),
        sa.UniqueConstraint("user_id", name="uq_store_profiles_user_id"),
        sa.CheckConstraint("service_radius_km >= 1 AND service_radius_km <= 100", name="ck_store_profiles_radius"),
        sa.CheckConstraint(_in("verification_status", VERIFICATION), name="ck_store_profiles_verification_status"),
    )
    op.create_index("ix_store_profiles_location_gist", "store_profiles", ["location"], postgresql_using="gist")
    op.create_index("ix_store_profiles_verification_status", "store_profiles", ["verification_status"])

    op.create_table(
        "store_stock",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("store_id", sa.Uuid(), sa.ForeignKey("store_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("product_key", sa.String(length=120), nullable=False),
        sa.Column("in_stock", sa.Boolean(), nullable=False),
        _ts("updated_at"),
        sa.UniqueConstraint("store_id", "product_key", name="uq_store_stock_store_product"),
    )
    op.create_index("ix_store_stock_product_in_stock", "store_stock", ["product_key", "in_stock"])

    op.create_table(
        "operator_profiles",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("full_name", sa.String(length=150), nullable=False),
        sa.Column("rpc_number", sa.String(length=80), nullable=False),
        sa.Column("rpc_category", sa.String(length=40), nullable=True),
        sa.Column("rpc_valid_until", sa.Date(), nullable=False),
        sa.Column("rpto_name", sa.String(length=150), nullable=True),
        sa.Column("contact_phone", sa.String(length=32), nullable=False),
        sa.Column("base_location", Point4326(), nullable=False),
        sa.Column("service_radius_km", sa.Float(), server_default="50", nullable=False),
        *_verification_columns(),
        sa.UniqueConstraint("user_id", name="uq_operator_profiles_user_id"),
        sa.CheckConstraint("service_radius_km >= 1 AND service_radius_km <= 200", name="ck_operator_profiles_radius"),
        sa.CheckConstraint(_in("verification_status", VERIFICATION), name="ck_operator_profiles_verification_status"),
    )
    op.create_index("ix_operator_profiles_base_location_gist", "operator_profiles", ["base_location"], postgresql_using="gist")
    op.create_index("ix_operator_profiles_verification_status", "operator_profiles", ["verification_status"])

    op.create_table(
        "drones",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("operator_id", sa.Uuid(), sa.ForeignKey("operator_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("uin", sa.String(length=40), nullable=False),
        sa.Column("make_model", sa.String(length=150), nullable=False),
        sa.Column("type_certificate_number", sa.String(length=80), nullable=True),
        sa.Column("autopilot", sa.String(length=12), nullable=False),
        sa.Column("tank_capacity_l", sa.Float(), nullable=False),
        sa.Column("spray_swath_m", sa.Float(), nullable=False),
        sa.Column("max_flow_l_per_min", sa.Float(), nullable=True),
        sa.Column("spray_actuator", sa.JSON(), nullable=False),
        sa.Column("camera", sa.JSON(), nullable=True),
        *_verification_columns(),
        sa.UniqueConstraint("uin", name="uq_drones_uin"),
        sa.CheckConstraint("autopilot IN ('px4', 'ardupilot')", name="ck_drones_autopilot"),
        sa.CheckConstraint("tank_capacity_l > 0", name="ck_drones_tank_capacity"),
        sa.CheckConstraint("spray_swath_m >= 1 AND spray_swath_m <= 15", name="ck_drones_spray_swath"),
        sa.CheckConstraint(_in("verification_status", VERIFICATION), name="ck_drones_verification_status"),
    )
    op.create_index("ix_drones_operator_id", "drones", ["operator_id"])

    op.create_table(
        "treatment_orders",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("farmer_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("field_id", sa.Uuid(), sa.ForeignKey("fields.id"), nullable=False),
        sa.Column("crop_cycle_id", sa.Uuid(), sa.ForeignKey("crop_cycles.id"), nullable=True),
        sa.Column("analysis_id", sa.Uuid(), sa.ForeignKey("analyses.id"), nullable=False),
        sa.Column("crop_name", sa.String(length=100), nullable=False),
        sa.Column("target_condition", sa.String(length=150), nullable=False),
        sa.Column("product_key", sa.String(length=120), nullable=False),
        sa.Column("recommendation_snapshot", sa.JSON(), nullable=False),
        sa.Column("field_area_ha", sa.Float(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("search_radius_km", sa.Float(), server_default="25", nullable=False),
        sa.Column("store_id", sa.Uuid(), sa.ForeignKey("store_profiles.id"), nullable=True),
        sa.Column("operator_id", sa.Uuid(), sa.ForeignKey("operator_profiles.id"), nullable=True),
        sa.Column("drone_id", sa.Uuid(), sa.ForeignKey("drones.id"), nullable=True),
        _ts("farmer_ack_at"),
        sa.Column("cancel_reason", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        _ts("closed_at", True),
        sa.CheckConstraint(_in("status", ORDER_STATUSES), name="ck_treatment_orders_status"),
        sa.CheckConstraint("search_radius_km > 0 AND search_radius_km <= 100", name="ck_treatment_orders_radius"),
    )
    for column in ("farmer_id", "field_id", "product_key", "status", "store_id", "operator_id"):
        op.create_index(f"ix_treatment_orders_{column}", "treatment_orders", [column])
    op.create_index(
        "ux_orders_open_field_product", "treatment_orders", ["field_id", "product_key"], unique=True,
        postgresql_where=sa.text("status NOT IN ('CLOSED', 'CANCELLED')"),
    )

    op.create_table(
        "order_offers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("treatment_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("party_type", sa.String(length=10), nullable=False),
        sa.Column("store_id", sa.Uuid(), sa.ForeignKey("store_profiles.id"), nullable=True),
        sa.Column("operator_id", sa.Uuid(), sa.ForeignKey("operator_profiles.id"), nullable=True),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("distance_m", sa.Float(), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        _ts("offered_at"),
        _ts("expires_at"),
        _ts("responded_at", True),
        sa.Column("decline_reason", sa.String(length=300), nullable=True),
        sa.CheckConstraint("party_type IN ('store', 'operator')", name="ck_order_offers_party_type"),
        sa.CheckConstraint(_in("status", OFFER_STATUSES), name="ck_order_offers_status"),
        sa.CheckConstraint(
            "(party_type = 'store' AND store_id IS NOT NULL AND operator_id IS NULL) OR "
            "(party_type = 'operator' AND operator_id IS NOT NULL AND store_id IS NULL)",
            name="ck_order_offers_party_match",
        ),
    )
    op.create_index("ix_order_offers_order_id", "order_offers", ["order_id"])
    op.create_index("ix_order_offers_store_status", "order_offers", ["store_id", "status"])
    op.create_index("ix_order_offers_operator_status", "order_offers", ["operator_id", "status"])
    op.create_index("ix_order_offers_status_expires", "order_offers", ["status", "expires_at"])
    op.create_index(
        "ux_order_offers_one_open", "order_offers", ["order_id", "party_type"], unique=True,
        postgresql_where=sa.text("status = 'OFFERED'"),
    )

    op.create_table(
        "order_status_history",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("treatment_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("from_status", sa.String(length=30), nullable=True),
        sa.Column("to_status", sa.String(length=30), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("actor_role", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        _ts("created_at"),
    )
    op.create_index("ix_order_status_history_order_id", "order_status_history", ["order_id"])
    op.create_index("ix_order_status_history_created_at", "order_status_history", ["created_at"])

    op.create_table(
        "chemical_loads",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("treatment_orders.id"), nullable=False),
        sa.Column("store_id", sa.Uuid(), sa.ForeignKey("store_profiles.id"), nullable=False),
        sa.Column("drone_id", sa.Uuid(), sa.ForeignKey("drones.id"), nullable=False),
        sa.Column("product_key", sa.String(length=120), nullable=False),
        sa.Column("batch_number", sa.String(length=80), nullable=False),
        sa.Column("quantity_value", sa.Float(), nullable=False),
        sa.Column("quantity_unit", sa.String(length=8), nullable=False),
        sa.Column("manufacture_date", sa.Date(), nullable=True),
        sa.Column("expiry_date", sa.Date(), nullable=False),
        sa.Column("confirmed_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        _ts("confirmed_at"),
        sa.UniqueConstraint("order_id", name="uq_chemical_loads_order_id"),
        sa.CheckConstraint("quantity_value > 0", name="ck_chemical_loads_quantity"),
        sa.CheckConstraint("quantity_unit IN ('L', 'mL', 'kg', 'g')", name="ck_chemical_loads_unit"),
    )

    # drone_missions <-> spot_maps reference each other; the mission side FK is added after both exist.
    op.create_table(
        "drone_missions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("treatment_orders.id"), nullable=False),
        sa.Column("mission_type", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("autopilot", sa.String(length=12), nullable=False),
        sa.Column("params", sa.JSON(), nullable=False),
        sa.Column("spray_cell_source", sa.String(length=20), nullable=True),
        sa.Column("spot_map_id", sa.Uuid(), nullable=True),
        sa.Column("plan_json", sa.JSON(), nullable=False),
        sa.Column("plan_sha256", sa.String(length=64), nullable=False),
        sa.Column("geofence", Polygon4326(), nullable=False),
        sa.Column("waypoint_count", sa.Integer(), nullable=False),
        sa.Column("spray_area_ha", sa.Float(), nullable=True),
        sa.Column("est_distance_m", sa.Float(), nullable=False),
        sa.Column("est_duration_s", sa.Float(), nullable=False),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("approved_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        _ts("approved_at", True),
        sa.Column("approved_plan_sha256", sa.String(length=64), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint("mission_type IN ('survey', 'spray')", name="ck_drone_missions_type"),
        sa.CheckConstraint(_in("status", MISSION_STATUSES), name="ck_drone_missions_status"),
        sa.CheckConstraint("autopilot IN ('px4', 'ardupilot')", name="ck_drone_missions_autopilot"),
        sa.CheckConstraint(
            "spray_cell_source IS NULL OR " + _in("spray_cell_source", SPRAY_CELL_SOURCES),
            name="ck_drone_missions_spray_cell_source",
        ),
    )
    op.create_index("ix_drone_missions_order_id", "drone_missions", ["order_id"])
    op.create_index("ix_drone_missions_order_type_status", "drone_missions", ["order_id", "mission_type", "status"])

    op.create_table(
        "survey_images",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("mission_id", sa.Uuid(), sa.ForeignKey("drone_missions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("lat", sa.Float(), nullable=False),
        sa.Column("lon", sa.Float(), nullable=False),
        sa.Column("alt_agl_m", sa.Float(), nullable=True),
        sa.Column("yaw_deg", sa.Float(), nullable=True),
        _ts("captured_at", True),
        sa.Column("width_px", sa.Integer(), nullable=False),
        sa.Column("height_px", sa.Integer(), nullable=False),
        sa.Column("uploaded_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        _ts("uploaded_at"),
        sa.UniqueConstraint("mission_id", "sha256", name="uq_survey_images_mission_sha256"),
    )
    op.create_index("ix_survey_images_mission_id", "survey_images", ["mission_id"])

    op.create_table(
        "spot_maps",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("survey_mission_id", sa.Uuid(), sa.ForeignKey("drone_missions.id"), nullable=False),
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("treatment_orders.id"), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("grid_m", sa.Float(), nullable=False),
        sa.Column("cells", sa.JSON(), nullable=True),
        sa.Column("operator_selection", sa.JSON(), nullable=True),
        sa.Column("selection_edited_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("model_name", sa.String(length=150), nullable=True),
        sa.Column("model_version", sa.String(length=80), nullable=True),
        sa.Column("threshold", sa.Float(), nullable=True),
        sa.Column("abstained_fraction", sa.Float(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("job_id", sa.Uuid(), sa.ForeignKey("background_jobs.id"), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint(_in("status", SPOT_MAP_STATUSES), name="ck_spot_maps_status"),
    )
    op.create_index("ix_spot_maps_survey_mission_id", "spot_maps", ["survey_mission_id"])
    op.create_foreign_key("fk_drone_missions_spot_map_id", "drone_missions", "spot_maps", ["spot_map_id"], ["id"])

    op.create_table(
        "preflight_checks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("mission_id", sa.Uuid(), sa.ForeignKey("drone_missions.id"), nullable=False),
        sa.Column("operator_id", sa.Uuid(), sa.ForeignKey("operator_profiles.id"), nullable=False),
        sa.Column("weather", sa.JSON(), nullable=False),
        sa.Column("thresholds", sa.JSON(), nullable=False),
        sa.Column("weather_ok", sa.Boolean(), nullable=False),
        sa.Column("checklist", sa.JSON(), nullable=False),
        sa.Column("result", sa.String(length=8), nullable=False),
        sa.Column("blocked_reasons", sa.JSON(), nullable=False),
        _ts("created_at"),
        sa.CheckConstraint("result IN ('PASS', 'BLOCKED')", name="ck_preflight_checks_result"),
    )
    op.create_index("ix_preflight_checks_mission_id", "preflight_checks", ["mission_id"])
    op.create_index("ix_preflight_checks_created_at", "preflight_checks", ["created_at"])

    op.create_table(
        "mission_logs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("mission_id", sa.Uuid(), sa.ForeignKey("drone_missions.id"), nullable=False),
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("treatment_orders.id"), nullable=False),
        sa.Column("operator_id", sa.Uuid(), sa.ForeignKey("operator_profiles.id"), nullable=False),
        sa.Column("outcome", sa.String(length=10), nullable=False),
        sa.Column("is_simulation", sa.Boolean(), nullable=False),
        _ts("started_at"),
        _ts("ended_at"),
        sa.Column("area_sprayed_ha", sa.Float(), nullable=True),
        sa.Column("spray_volume_l", sa.Float(), nullable=True),
        sa.Column("product_quantity_used", sa.Float(), nullable=True),
        sa.Column("product_quantity_unit", sa.String(length=8), nullable=True),
        sa.Column("product_key", sa.String(length=120), nullable=True),
        sa.Column("product_name", sa.String(length=200), nullable=True),
        sa.Column("active_ingredient", sa.String(length=200), nullable=True),
        sa.Column("cib_rc_registration_no", sa.String(length=80), nullable=True),
        sa.Column("batch_number", sa.String(length=80), nullable=True),
        sa.Column("drone_uin", sa.String(length=40), nullable=True),
        sa.Column("operator_name", sa.String(length=150), nullable=True),
        sa.Column("rpc_number", sa.String(length=80), nullable=True),
        sa.Column("store_name", sa.String(length=150), nullable=True),
        sa.Column("store_licence_number", sa.String(length=80), nullable=True),
        sa.Column("preflight_id", sa.Uuid(), sa.ForeignKey("preflight_checks.id"), nullable=True),
        sa.Column("telemetry_path", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        _ts("reported_at", True),
        _ts("created_at"),
        sa.UniqueConstraint("mission_id", name="uq_mission_logs_mission_id"),
        sa.CheckConstraint("outcome IN ('completed', 'aborted')", name="ck_mission_logs_outcome"),
    )
    op.create_index("ix_mission_logs_order_id", "mission_logs", ["order_id"])
    op.create_index("ix_mission_logs_operator_id", "mission_logs", ["operator_id"])

    op.create_table(
        "order_feedback",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("treatment_orders.id"), nullable=False),
        sa.Column("farmer_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("rating", sa.SmallInteger(), nullable=False),
        sa.Column("efficacy", sa.String(length=20), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("follow_up_analysis_id", sa.Uuid(), sa.ForeignKey("analyses.id"), nullable=True),
        _ts("created_at"),
        sa.UniqueConstraint("order_id", name="uq_order_feedback_order_id"),
        sa.CheckConstraint("rating >= 1 AND rating <= 5", name="ck_order_feedback_rating"),
        sa.CheckConstraint("efficacy IN ('improved', 'no_change', 'worse', 'too_early')", name="ck_order_feedback_efficacy"),
    )

    op.create_table(
        "push_subscriptions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("p256dh", sa.String(length=200), nullable=False),
        sa.Column("auth", sa.String(length=100), nullable=False),
        sa.Column("user_agent", sa.String(length=300), nullable=True),
        _ts("created_at"),
        _ts("revoked_at", True),
        sa.UniqueConstraint("endpoint", name="uq_push_subscriptions_endpoint"),
    )
    op.create_index("ix_push_subscriptions_user_id", "push_subscriptions", ["user_id"])

    # Seed the aerial model registry row (same pattern as d34f7e91ac20). Skipped if it already exists.
    registry = sa.table(
        "model_registry",
        sa.column("id", sa.Uuid()), sa.column("model_key", sa.String()),
        sa.column("display_name", sa.String()), sa.column("status", sa.String()),
        sa.column("metadata_json", sa.JSON()), sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    exists = op.get_bind().execute(
        sa.text("SELECT 1 FROM model_registry WHERE model_key = :key"), {"key": SEED_KEY}
    ).first()
    if exists is None:
        now = datetime.now(timezone.utc)
        op.bulk_insert(registry, [{
            "id": uuid4(), "model_key": SEED_KEY, "display_name": "Aerial Spot Detector", "status": "PLANNED",
            "metadata_json": {"note": "UAV spot map for spray planning. Enabled only when evaluation.json says releasable."},
            "created_at": now, "updated_at": now,
        }])


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM model_registry WHERE model_key = :key").bindparams(key=SEED_KEY))

    op.drop_index("ix_push_subscriptions_user_id", table_name="push_subscriptions")
    op.drop_table("push_subscriptions")
    op.drop_table("order_feedback")
    op.drop_index("ix_mission_logs_operator_id", table_name="mission_logs")
    op.drop_index("ix_mission_logs_order_id", table_name="mission_logs")
    op.drop_table("mission_logs")
    op.drop_index("ix_preflight_checks_created_at", table_name="preflight_checks")
    op.drop_index("ix_preflight_checks_mission_id", table_name="preflight_checks")
    op.drop_table("preflight_checks")
    op.drop_constraint("fk_drone_missions_spot_map_id", "drone_missions", type_="foreignkey")
    op.drop_index("ix_spot_maps_survey_mission_id", table_name="spot_maps")
    op.drop_table("spot_maps")
    op.drop_index("ix_survey_images_mission_id", table_name="survey_images")
    op.drop_table("survey_images")
    op.drop_index("ix_drone_missions_order_type_status", table_name="drone_missions")
    op.drop_index("ix_drone_missions_order_id", table_name="drone_missions")
    op.drop_table("drone_missions")
    op.drop_table("chemical_loads")
    op.drop_index("ix_order_status_history_created_at", table_name="order_status_history")
    op.drop_index("ix_order_status_history_order_id", table_name="order_status_history")
    op.drop_table("order_status_history")
    op.drop_index("ux_order_offers_one_open", table_name="order_offers")
    op.drop_index("ix_order_offers_status_expires", table_name="order_offers")
    op.drop_index("ix_order_offers_operator_status", table_name="order_offers")
    op.drop_index("ix_order_offers_store_status", table_name="order_offers")
    op.drop_index("ix_order_offers_order_id", table_name="order_offers")
    op.drop_table("order_offers")
    op.drop_index("ux_orders_open_field_product", table_name="treatment_orders")
    for column in ("operator_id", "store_id", "status", "product_key", "field_id", "farmer_id"):
        op.drop_index(f"ix_treatment_orders_{column}", table_name="treatment_orders")
    op.drop_table("treatment_orders")
    op.drop_index("ix_drones_operator_id", table_name="drones")
    op.drop_table("drones")
    op.drop_index("ix_operator_profiles_verification_status", table_name="operator_profiles")
    op.drop_index("ix_operator_profiles_base_location_gist", table_name="operator_profiles")
    op.drop_table("operator_profiles")
    op.drop_index("ix_store_stock_product_in_stock", table_name="store_stock")
    op.drop_table("store_stock")
    op.drop_index("ix_store_profiles_verification_status", table_name="store_profiles")
    op.drop_index("ix_store_profiles_location_gist", table_name="store_profiles")
    op.drop_table("store_profiles")

    op.drop_column("analyses", "frame_summary")
    op.drop_column("analyses", "video_path")
    op.drop_column("analyses", "media_type")
