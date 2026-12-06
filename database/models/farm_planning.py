"""Farm planning tables: weather alerts (dedupe + history) and the mandi price cache.

Spec: docs/farm_planning/SPEC.md sections 1 and 4. Created by migration f8c1a2b3d4e5.
"""
from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, CheckConstraint, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base


ALERT_CODES = (
    "heavy_rain", "very_heavy_rain", "extremely_heavy_rain", "high_wind", "thunderstorm_hail", "heat", "cold_frost",
)
ALERT_SEVERITIES = ("warning", "severe", "extreme")


def _in(column: str, values) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


class WeatherAlert(Base):
    """One row per field + rule code + forecast day. A severity upgrade updates the row and notifies again."""

    __tablename__ = "weather_alerts"
    __table_args__ = (
        UniqueConstraint("field_id", "code", "forecast_date", name="uq_weather_alerts_field_code_day"),
        CheckConstraint(_in("code", ALERT_CODES), name="ck_weather_alerts_code"),
        CheckConstraint(_in("severity", ALERT_SEVERITIES), name="ck_weather_alerts_severity"),
        Index("ix_weather_alerts_owner_active", "owner_id", "dismissed_at", "forecast_date"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    field_id: Mapped[UUID] = mapped_column(ForeignKey("fields.id", ondelete="CASCADE"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    forecast_date: Mapped[date] = mapped_column(Date, nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(20), nullable=False)
    rule: Mapped[str] = mapped_column(String(200), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    advice: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="open-meteo", server_default="open-meteo")
    notify_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MarketPriceCache(Base):
    """Agmarknet (data.gov.in) records for one state/district, kept for 24 h.

    `records` holds only the normalised fields the estimate needs (no API key, no raw URL).
    """

    __tablename__ = "market_price_cache"
    __table_args__ = (UniqueConstraint("cache_key", name="uq_market_price_cache_key"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    cache_key: Mapped[str] = mapped_column(String(240), nullable=False)
    state: Mapped[str] = mapped_column(String(100), nullable=False)
    district: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    records: Mapped[list] = mapped_column(JSON, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
