from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, Index, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base


class ModelRegistryEntry(Base):
    __tablename__ = "model_registry"
    # Mirrors migration d34f7e91ac20: a unique constraint plus a plain index.
    __table_args__ = (Index("ix_model_registry_model_key", "model_key"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    model_key: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(150), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="PLANNED", server_default="PLANNED")
    version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    artifact_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
