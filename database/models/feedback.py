from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base


class AnalysisFeedback(Base):
    __tablename__ = "analysis_feedback"
    __table_args__ = (UniqueConstraint("analysis_id", name="uq_analysis_feedback_analysis_id"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    analysis_id: Mapped[UUID] = mapped_column(ForeignKey("analyses.id", ondelete="CASCADE"), nullable=False, index=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    verdict: Mapped[str] = mapped_column(String(20), nullable=False)
    expected_condition: Mapped[str | None] = mapped_column(String(150), nullable=True)
    expected_crop: Mapped[str | None] = mapped_column(String(100), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_status: Mapped[str] = mapped_column(String(20), default="UNREVIEWED", nullable=False)
    reviewer_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    verified_condition: Mapped[str | None] = mapped_column(String(150), nullable=True)
    verified_crop: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Opt-in by the farmer: only photos with consent are ever exported for model training.
    training_consent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
