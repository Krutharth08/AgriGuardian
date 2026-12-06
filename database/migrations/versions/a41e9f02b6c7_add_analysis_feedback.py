"""add user feedback and agronomist review fields for analyses

Revision ID: a41e9f02b6c7
Revises: f31d7038ac22
Create Date: 2026-10-07 15:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a41e9f02b6c7"
down_revision: Union[str, Sequence[str], None] = "f31d7038ac22"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "analysis_feedback",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("analysis_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("verdict", sa.String(length=20), nullable=False),
        sa.Column("expected_condition", sa.String(length=150), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("review_status", sa.String(length=20), server_default="UNREVIEWED", nullable=False),
        sa.Column("reviewer_id", sa.Uuid(), nullable=True),
        sa.Column("verified_condition", sa.String(length=150), nullable=True),
        sa.Column("review_notes", sa.Text(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_id"], ["analyses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("analysis_id", name="uq_analysis_feedback_analysis_id"),
    )
    op.create_index("ix_analysis_feedback_analysis_id", "analysis_feedback", ["analysis_id"], unique=False)
    op.create_index("ix_analysis_feedback_owner_id", "analysis_feedback", ["owner_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_analysis_feedback_owner_id", table_name="analysis_feedback")
    op.drop_index("ix_analysis_feedback_analysis_id", table_name="analysis_feedback")
    op.drop_table("analysis_feedback")
