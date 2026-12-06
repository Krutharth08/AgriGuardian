"""add action outcomes

Revision ID: d9472e0bc813
Revises: c7a61f39d204
Create Date: 2026-10-07 18:30:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d9472e0bc813"
down_revision: Union[str, Sequence[str], None] = "c7a61f39d204"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "farm_outcomes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("action_id", sa.Uuid(), nullable=False),
        sa.Column("outcome_date", sa.Date(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["action_id"], ["farm_actions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("action_id", name="uq_farm_outcomes_action_id"),
    )
    op.create_index("ix_farm_outcomes_owner_id", "farm_outcomes", ["owner_id"])
    op.create_index("ix_farm_outcomes_action_id", "farm_outcomes", ["action_id"])


def downgrade() -> None:
    op.drop_index("ix_farm_outcomes_action_id", table_name="farm_outcomes")
    op.drop_index("ix_farm_outcomes_owner_id", table_name="farm_outcomes")
    op.drop_table("farm_outcomes")
