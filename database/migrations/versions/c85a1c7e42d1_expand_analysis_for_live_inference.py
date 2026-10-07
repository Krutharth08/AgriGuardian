"""expand analysis records for live model inference

Revision ID: c85a1c7e42d1
Revises: bb8ba69c3688
Create Date: 2026-10-07 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c85a1c7e42d1"
down_revision: Union[str, Sequence[str], None] = "bb8ba69c3688"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("analyses", "field_id", existing_type=sa.Uuid(), nullable=True)
    op.add_column("analyses", sa.Column("health_status", sa.String(length=30), nullable=True))
    op.add_column("analyses", sa.Column("top_predictions", sa.JSON(), nullable=True))
    op.add_column("analyses", sa.Column("inference_ms", sa.Float(), nullable=True))
    op.add_column("analyses", sa.Column("notes", sa.Text(), nullable=True))
    op.add_column("analyses", sa.Column("error", sa.Text(), nullable=True))
    op.add_column(
        "analyses",
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute("UPDATE analyses SET updated_at = created_at WHERE updated_at IS NULL")
    op.alter_column("analyses", "updated_at", nullable=False)


def downgrade() -> None:
    has_unassociated = op.get_bind().execute(
        sa.text("SELECT 1 FROM analyses WHERE field_id IS NULL LIMIT 1")
    ).first()
    if has_unassociated:
        raise RuntimeError(
            "Cannot restore analyses.field_id to NOT NULL while analyses exist without a field."
        )
    op.drop_column("analyses", "updated_at")
    op.drop_column("analyses", "error")
    op.drop_column("analyses", "notes")
    op.drop_column("analyses", "inference_ms")
    op.drop_column("analyses", "top_predictions")
    op.drop_column("analyses", "health_status")
    op.alter_column("analyses", "field_id", existing_type=sa.Uuid(), nullable=False)
