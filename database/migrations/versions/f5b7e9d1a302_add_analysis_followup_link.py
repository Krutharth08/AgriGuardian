"""add explicit analysis follow-up relationship

Revision ID: f5b7e9d1a302
Revises: e44c78fa192b
Create Date: 2026-10-07 17:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f5b7e9d1a302"
down_revision: Union[str, Sequence[str], None] = "e44c78fa192b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("analyses", sa.Column("previous_analysis_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_analyses_previous_analysis_id", "analyses", "analyses", ["previous_analysis_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_analyses_previous_analysis_id", "analyses", ["previous_analysis_id"])


def downgrade() -> None:
    op.drop_index("ix_analyses_previous_analysis_id", table_name="analyses")
    op.drop_constraint("fk_analyses_previous_analysis_id", "analyses", type_="foreignkey")
    op.drop_column("analyses", "previous_analysis_id")
