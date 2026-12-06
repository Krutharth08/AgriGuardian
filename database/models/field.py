from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.base import Base
from database.geometry import Polygon4326


class Field(Base):
    __tablename__ = "fields"
    # Declared so Alembic autogenerate matches migration c7a61f39d204 and
    # never proposes dropping the spatial index.
    __table_args__ = (Index("ix_fields_boundary_gist", "boundary", postgresql_using="gist"),)

    id: Mapped[UUID] = mapped_column(
        primary_key=True,
        default=uuid4,
    )

    farm_id: Mapped[UUID] = mapped_column(
        ForeignKey("farms.id"),
        nullable=False,
        index=True,
    )

    name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    area_hectares: Mapped[float] = mapped_column(
        nullable=False,
    )

    latitude: Mapped[float | None] = mapped_column(
        nullable=True,
    )

    longitude: Mapped[float | None] = mapped_column(
        nullable=True,
    )

    soil_type: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    boundary: Mapped[dict | None] = mapped_column(Polygon4326(), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=datetime.utcnow,
        nullable=False,
    )

    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    farm: Mapped["Farm"] = relationship(
        back_populates="fields",
    )

    crop_cycles: Mapped[list["CropCycle"]] = relationship(
        back_populates="field",
        cascade="all, delete-orphan",
    )
