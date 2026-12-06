from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.base import Base


IRRIGATION_TYPES = ("rainfed", "canal", "borewell", "drip", "sprinkler", "other")


class CropCycle(Base):
    __tablename__ = "crop_cycles"
    # Farm planning (docs/farm_planning/SPEC.md section 2); mirrored in migration f8c1a2b3d4e5.
    __table_args__ = (
        CheckConstraint("sown_area_ha IS NULL OR sown_area_ha > 0", name="ck_crop_cycles_sown_area_positive"),
        CheckConstraint("seed_quantity_kg IS NULL OR seed_quantity_kg >= 0", name="ck_crop_cycles_seed_quantity_nonneg"),
        CheckConstraint("seed_cost_inr IS NULL OR seed_cost_inr >= 0", name="ck_crop_cycles_seed_cost_nonneg"),
        CheckConstraint("input_costs_inr IS NULL OR input_costs_inr >= 0", name="ck_crop_cycles_input_costs_nonneg"),
        CheckConstraint("actual_yield_kg IS NULL OR actual_yield_kg >= 0", name="ck_crop_cycles_actual_yield_nonneg"),
        CheckConstraint(
            "irrigation IS NULL OR irrigation IN (" + ", ".join(f"'{value}'" for value in IRRIGATION_TYPES) + ")",
            name="ck_crop_cycles_irrigation",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        primary_key=True,
        default=uuid4,
    )

    field_id: Mapped[UUID] = mapped_column(
        ForeignKey("fields.id"),
        nullable=False,
        index=True,
    )

    crop_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    growth_stage: Mapped[str] = mapped_column(
        String(80), default="not_recorded", server_default="not_recorded", nullable=False
    )

    variety: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    season: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    sowing_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
    )

    expected_harvest_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
    )

    actual_harvest_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(50),
        default="ACTIVE",
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=datetime.utcnow,
        nullable=False,
    )

    # Optional crop record details (all nullable; farmer-entered).
    sown_area_ha: Mapped[float | None] = mapped_column(Numeric(12, 4, asdecimal=False), nullable=True)
    seed_quantity_kg: Mapped[float | None] = mapped_column(Numeric(14, 3, asdecimal=False), nullable=True)
    seed_source: Mapped[str | None] = mapped_column(String(120), nullable=True)
    seed_cost_inr: Mapped[float | None] = mapped_column(Numeric(14, 2, asdecimal=False), nullable=True)
    irrigation: Mapped[str | None] = mapped_column(String(20), nullable=True)
    previous_crop: Mapped[str | None] = mapped_column(String(100), nullable=True)
    input_costs_inr: Mapped[float | None] = mapped_column(Numeric(14, 2, asdecimal=False), nullable=True)
    actual_yield_kg: Mapped[float | None] = mapped_column(Numeric(14, 3, asdecimal=False), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    field: Mapped["Field"] = relationship(
        back_populates="crop_cycles",
    )
