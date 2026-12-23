"""Soil checks and the Agronomist Connect directory."""
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, Boolean, CheckConstraint, DateTime, Float, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base

SOIL_TYPES = ("alluvial", "black", "red_yellow", "laterite", "arid")
SEASONS = ("kharif", "rabi", "zaid")
VERIFICATION_STATUSES = ("PENDING", "VERIFIED", "REJECTED", "SUSPENDED")


class SoilCheck(Base):
    """A farmer's soil check: optional photo, the soil type the farmer chose, optional Soil Health Card values.

    The soil type is always the farmer's own choice (soil_type_source = "farmer"); no soil-photo model is
    released yet. recommendations is the sourced suggestion list as shown at the time of the check.
    """

    __tablename__ = "soil_checks"
    __table_args__ = (
        CheckConstraint(f"soil_type IN {SOIL_TYPES}", name="ck_soil_checks_soil_type"),
        CheckConstraint(f"season IN {SEASONS}", name="ck_soil_checks_season"),
        CheckConstraint("soil_type_source IN ('farmer')", name="ck_soil_checks_soil_type_source"),
        CheckConstraint("ph IS NULL OR (ph >= 0 AND ph <= 14)", name="ck_soil_checks_ph"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    field_id: Mapped[UUID | None] = mapped_column(ForeignKey("fields.id", ondelete="SET NULL"), nullable=True, index=True)
    photo_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    soil_type: Mapped[str] = mapped_column(String(20), nullable=False)
    soil_type_source: Mapped[str] = mapped_column(String(20), nullable=False, default="farmer")
    season: Mapped[str] = mapped_column(String(10), nullable=False)
    previous_crop: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ph: Mapped[float | None] = mapped_column(Float, nullable=True)
    ec_ds_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    organic_carbon_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    nitrogen_kg_ha: Mapped[float | None] = mapped_column(Float, nullable=True)
    phosphorus_kg_ha: Mapped[float | None] = mapped_column(Float, nullable=True)
    potassium_kg_ha: Mapped[float | None] = mapped_column(Float, nullable=True)
    recommendations: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class AgronomistProfile(Base):
    """A directory listing an agronomist creates. Shown to farmers only after an administrator verifies it."""

    __tablename__ = "agronomist_profiles"
    __table_args__ = (
        CheckConstraint("verification_status IN ('PENDING', 'VERIFIED', 'REJECTED', 'SUSPENDED')",
                        name="ck_agronomist_profiles_verification_status"),
        CheckConstraint("consent_to_share_contact", name="ck_agronomist_profiles_consent"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    qualification: Mapped[str] = mapped_column(String(200), nullable=False)
    organisation: Mapped[str] = mapped_column(String(200), nullable=False)
    credential_note: Mapped[str] = mapped_column(Text, nullable=False)
    phone: Mapped[str] = mapped_column(String(20), nullable=False)
    whatsapp: Mapped[str | None] = mapped_column(String(20), nullable=True)
    languages: Mapped[list] = mapped_column(JSON, nullable=False)
    crops: Mapped[list] = mapped_column(JSON, nullable=False)
    district: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    state: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    available_hours: Mapped[str] = mapped_column(String(200), nullable=False)
    consent_to_share_contact: Mapped[bool] = mapped_column(Boolean, nullable=False)
    verification_status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING", index=True)
    verification_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
