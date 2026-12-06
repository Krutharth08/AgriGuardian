from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, String, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.base import Base


class User(Base):
    """Application profile keyed by the immutable Supabase Auth user ID."""

    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True, index=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    profile_photo_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    language: Mapped[str] = mapped_column(String(16), default="en", nullable=False)
    role: Mapped[str] = mapped_column(String(30), default="farmer", nullable=False)
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Farm planning: weather alerts on/off (docs/farm_planning/SPEC.md section 1). Default on.
    weather_alerts_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    farms: Mapped[list["Farm"]] = relationship(back_populates="owner")
