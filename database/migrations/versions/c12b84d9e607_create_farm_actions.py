"""create owner-scoped farm actions

Revision ID: c12b84d9e607
Revises: a41e9f02b6c7
Create Date: 2026-10-07 16:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c12b84d9e607"
down_revision: Union[str, Sequence[str], None] = "a41e9f02b6c7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "farm_actions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("field_id", sa.Uuid(), nullable=True),
        sa.Column("crop_cycle_id", sa.Uuid(), nullable=True),
        sa.Column("action_type", sa.String(length=60), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("action_date", sa.Date(), nullable=False),
        sa.Column("responsible_person", sa.String(length=150), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="PLANNED", nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("safety_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["field_id"], ["fields.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["crop_cycle_id"], ["crop_cycles.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_farm_actions_owner_id", "farm_actions", ["owner_id"])
    op.create_index("ix_farm_actions_field_id", "farm_actions", ["field_id"])
    op.create_index("ix_farm_actions_crop_cycle_id", "farm_actions", ["crop_cycle_id"])


def downgrade() -> None:
    op.drop_index("ix_farm_actions_crop_cycle_id", table_name="farm_actions")
    op.drop_index("ix_farm_actions_field_id", table_name="farm_actions")
    op.drop_index("ix_farm_actions_owner_id", table_name="farm_actions")
    op.drop_table("farm_actions")
