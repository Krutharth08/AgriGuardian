from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.base import Base


class Analysis(Base):
    __tablename__ = "analyses"

    id: Mapped[UUID] = mapped_column(
        primary_key=True,
        default=uuid4,
    )

    owner_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id"), nullable=True, index=True
    )

    field_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("fields.id"),
        nullable=True,
        index=True,
    )

    crop_cycle_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("crop_cycles.id"),
        nullable=True,
        index=True,
    )

    previous_analysis_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("analyses.id", ondelete="SET NULL"), nullable=True, index=True
    )

    analysis_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    image_path: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    crop_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    disease_name: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    confidence: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    severity: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    risk_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(50),
        default="completed",
        nullable=False,
    )

    model_name: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    model_version: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    device: Mapped[str | None] = mapped_column(String(30), nullable=True)

    health_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    health_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    top_predictions: Mapped[list | None] = mapped_column(JSON, nullable=True)
    condition_classifier_used: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    abstained: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    crop_check: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    inference_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Drone feature (migration d5a2c8f4b911): video analyses keep the original clip in
    # video_path and the representative frame (JPEG) in image_path.
    media_type: Mapped[str] = mapped_column(String(10), default="image", server_default="image", nullable=False)
    video_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    frame_summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=datetime.utcnow,
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
        nullable=False,
    )

    field = relationship("Field")

    crop_cycle = relationship("CropCycle")
    previous_analysis = relationship("Analysis", remote_side="Analysis.id", foreign_keys=[previous_analysis_id])

    @property
    def failure_reason(self) -> str | None:
        """User-safe failure summary; raw exception text stays server-side."""
        if self.status != "failed":
            return None
        return "Inference failed. No prediction was saved. Check model readiness and try again."
