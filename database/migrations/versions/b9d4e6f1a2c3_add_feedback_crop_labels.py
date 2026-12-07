"""add crop labels and training consent to analysis feedback (learning loop)

Additive only: two nullable columns and one boolean defaulting to false (existing feedback is never
treated as consented). Downgrade drops exactly those columns.

Revision ID: b9d4e6f1a2c3
Revises: f8c1a2b3d4e5
Create Date: 2026-12-07 10:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b9d4e6f1a2c3"
down_revision: Union[str, Sequence[str], None] = "f8c1a2b3d4e5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("analysis_feedback", sa.Column("expected_crop", sa.String(length=100), nullable=True))
    op.add_column("analysis_feedback", sa.Column("verified_crop", sa.String(length=100), nullable=True))
    op.add_column("analysis_feedback", sa.Column("training_consent", sa.Boolean(), nullable=False,
                                                 server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("analysis_feedback", "training_consent")
    op.drop_column("analysis_feedback", "verified_crop")
    op.drop_column("analysis_feedback", "expected_crop")
