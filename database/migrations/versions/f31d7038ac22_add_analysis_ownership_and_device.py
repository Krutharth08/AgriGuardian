"""associate analysis records with their creator and record inference device

Revision ID: f31d7038ac22
Revises: e20b6413da31
Create Date: 2026-10-07 14:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f31d7038ac22"
down_revision: Union[str, Sequence[str], None] = "e20b6413da31"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("analyses", sa.Column("owner_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_analyses_owner_id_users", "analyses", "users", ["owner_id"], ["id"])
    op.create_index("ix_analyses_owner_id", "analyses", ["owner_id"], unique=False)
    op.add_column("analyses", sa.Column("device", sa.String(length=30), nullable=True))


def downgrade() -> None:
    op.drop_column("analyses", "device")
    op.drop_index("ix_analyses_owner_id", table_name="analyses")
    op.drop_constraint("fk_analyses_owner_id_users", "analyses", type_="foreignkey")
    op.drop_column("analyses", "owner_id")
