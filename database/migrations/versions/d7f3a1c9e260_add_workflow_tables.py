"""add treatment_reviews (agronomist review queue) and analysis_followups (treatment follow-up)

Additive only: two new tables. Downgrade drops exactly these two tables and refuses if either holds rows,
so review history or farmer outcomes are never erased by a downgrade.

Revision ID: d7f3a1c9e260
Revises: c4e7a9b2d815
Create Date: 2026-12-08 01:30:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d7f3a1c9e260"
down_revision: Union[str, Sequence[str], None] = "c4e7a9b2d815"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "treatment_reviews",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("entry_id", sa.String(120), nullable=False),
        sa.Column("entry_sha256", sa.String(64), nullable=False),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("approved_for_drone", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("drone_approval", sa.JSON(), nullable=True),
        sa.Column("reviewer_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("reviewer_name", sa.String(150), nullable=False),
        sa.Column("reviewer_credentials", sa.String(300), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("decision IN ('verified', 'retired', 'pending_review')", name="ck_treatment_reviews_decision"),
        sa.CheckConstraint("NOT approved_for_drone OR decision = 'verified'", name="ck_treatment_reviews_drone_needs_verified"),
    )
    op.create_index("ix_treatment_reviews_entry_id", "treatment_reviews", ["entry_id"])
    op.create_index("ix_treatment_reviews_reviewer_id", "treatment_reviews", ["reviewer_id"])
    op.create_index("ix_treatment_reviews_created_at", "treatment_reviews", ["created_at"])

    op.create_table(
        "analysis_followups",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("analysis_id", sa.Uuid(), sa.ForeignKey("analyses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="due"),
        sa.Column("outcome", sa.String(20), nullable=True),
        sa.Column("followup_analysis_id", sa.Uuid(), sa.ForeignKey("analyses.id", ondelete="SET NULL"), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("analysis_id", name="uq_analysis_followups_analysis_id"),
        sa.CheckConstraint("status IN ('due', 'done', 'dismissed')", name="ck_analysis_followups_status"),
        sa.CheckConstraint("outcome IS NULL OR outcome IN ('improved', 'no_change', 'worse', 'not_treated')", name="ck_analysis_followups_outcome"),
    )
    op.create_index("ix_analysis_followups_analysis_id", "analysis_followups", ["analysis_id"])
    op.create_index("ix_analysis_followups_owner_id", "analysis_followups", ["owner_id"])
    op.create_index("ix_analysis_followups_due_at", "analysis_followups", ["due_at"])


def downgrade() -> None:
    bind = op.get_bind()
    for table in ("treatment_reviews", "analysis_followups"):
        if bind.execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})")).scalar():
            raise RuntimeError(f"Refusing to downgrade: {table} contains records. Export them first.")
    op.drop_index("ix_analysis_followups_due_at", table_name="analysis_followups")
    op.drop_index("ix_analysis_followups_owner_id", table_name="analysis_followups")
    op.drop_index("ix_analysis_followups_analysis_id", table_name="analysis_followups")
    op.drop_table("analysis_followups")
    op.drop_index("ix_treatment_reviews_created_at", table_name="treatment_reviews")
    op.drop_index("ix_treatment_reviews_reviewer_id", table_name="treatment_reviews")
    op.drop_index("ix_treatment_reviews_entry_id", table_name="treatment_reviews")
    op.drop_table("treatment_reviews")
