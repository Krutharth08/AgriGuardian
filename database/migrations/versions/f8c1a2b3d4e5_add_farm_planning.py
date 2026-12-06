"""add farm planning: crop record details, weather alerts, mandi price cache, alert preference

Spec: docs/farm_planning/SPEC.md sections 1-4. Additive only: nine nullable columns and six
CHECK constraints on crop_cycles, one defaulted boolean on users, two new tables. Downgrade
removes exactly those objects.

Revision ID: f8c1a2b3d4e5
Revises: d5a2c8f4b911
Create Date: 2026-12-03 12:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f8c1a2b3d4e5"
down_revision: Union[str, Sequence[str], None] = "d5a2c8f4b911"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

IRRIGATION_TYPES = ("rainfed", "canal", "borewell", "drip", "sprinkler", "other")
ALERT_CODES = (
    "heavy_rain", "very_heavy_rain", "extremely_heavy_rain", "high_wind", "thunderstorm_hail", "heat", "cold_frost",
)
ALERT_SEVERITIES = ("warning", "severe", "extreme")

CROP_CYCLE_COLUMNS = (
    ("sown_area_ha", sa.Numeric(12, 4)),
    ("seed_quantity_kg", sa.Numeric(14, 3)),
    ("seed_source", sa.String(length=120)),
    ("seed_cost_inr", sa.Numeric(14, 2)),
    ("irrigation", sa.String(length=20)),
    ("previous_crop", sa.String(length=100)),
    ("input_costs_inr", sa.Numeric(14, 2)),
    ("actual_yield_kg", sa.Numeric(14, 3)),
    ("notes", sa.Text()),
)
CROP_CYCLE_CHECKS = (
    ("ck_crop_cycles_sown_area_positive", "sown_area_ha IS NULL OR sown_area_ha > 0"),
    ("ck_crop_cycles_seed_quantity_nonneg", "seed_quantity_kg IS NULL OR seed_quantity_kg >= 0"),
    ("ck_crop_cycles_seed_cost_nonneg", "seed_cost_inr IS NULL OR seed_cost_inr >= 0"),
    ("ck_crop_cycles_input_costs_nonneg", "input_costs_inr IS NULL OR input_costs_inr >= 0"),
    ("ck_crop_cycles_actual_yield_nonneg", "actual_yield_kg IS NULL OR actual_yield_kg >= 0"),
    ("ck_crop_cycles_irrigation", "irrigation IS NULL OR irrigation IN (" + ", ".join(f"'{v}'" for v in IRRIGATION_TYPES) + ")"),
)


def _in(column, values):
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def upgrade() -> None:
    for name, column_type in CROP_CYCLE_COLUMNS:
        op.add_column("crop_cycles", sa.Column(name, column_type, nullable=True))
    for name, condition in CROP_CYCLE_CHECKS:
        op.create_check_constraint(name, "crop_cycles", condition)

    op.add_column("users", sa.Column("weather_alerts_enabled", sa.Boolean(), server_default=sa.true(), nullable=False))

    op.create_table(
        "weather_alerts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("field_id", sa.Uuid(), sa.ForeignKey("fields.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("severity", sa.String(length=20), nullable=False),
        sa.Column("forecast_date", sa.Date(), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("rule", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("advice", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=40), server_default="open-meteo", nullable=False),
        sa.Column("notify_count", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("field_id", "code", "forecast_date", name="uq_weather_alerts_field_code_day"),
        sa.CheckConstraint(_in("code", ALERT_CODES), name="ck_weather_alerts_code"),
        sa.CheckConstraint(_in("severity", ALERT_SEVERITIES), name="ck_weather_alerts_severity"),
    )
    op.create_index("ix_weather_alerts_field_id", "weather_alerts", ["field_id"])
    op.create_index("ix_weather_alerts_owner_active", "weather_alerts", ["owner_id", "dismissed_at", "forecast_date"])

    op.create_table(
        "market_price_cache",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("cache_key", sa.String(length=240), nullable=False),
        sa.Column("state", sa.String(length=100), nullable=False),
        sa.Column("district", sa.String(length=100), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("records", sa.JSON(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("cache_key", name="uq_market_price_cache_key"),
    )


def downgrade() -> None:
    op.drop_table("market_price_cache")
    op.drop_index("ix_weather_alerts_owner_active", table_name="weather_alerts")
    op.drop_index("ix_weather_alerts_field_id", table_name="weather_alerts")
    op.drop_table("weather_alerts")
    op.drop_column("users", "weather_alerts_enabled")
    for name, _condition in reversed(CROP_CYCLE_CHECKS):
        op.drop_constraint(name, "crop_cycles", type_="check")
    for name, _column_type in reversed(CROP_CYCLE_COLUMNS):
        op.drop_column("crop_cycles", name)
