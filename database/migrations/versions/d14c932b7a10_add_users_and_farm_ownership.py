"""add Supabase user profiles and farm ownership

Revision ID: d14c932b7a10
Revises: c85a1c7e42d1
Create Date: 2026-10-07 12:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d14c932b7a10"
down_revision: Union[str, Sequence[str], None] = "c85a1c7e42d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("phone", sa.String(length=32), nullable=True),
        sa.Column("name", sa.String(length=150), nullable=True),
        sa.Column("profile_photo_url", sa.String(length=2048), nullable=True),
        sa.Column("language", sa.String(length=16), server_default="en", nullable=False),
        sa.Column("role", sa.String(length=30), server_default="farmer", nullable=False),
        sa.Column("location", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=False)
    op.add_column("farms", sa.Column("owner_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_farms_owner_id_users", "farms", "users", ["owner_id"], ["id"])
    op.create_index("ix_farms_owner_id", "farms", ["owner_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_farms_owner_id", table_name="farms")
    op.drop_constraint("fk_farms_owner_id_users", "farms", type_="foreignkey")
    op.drop_column("farms", "owner_id")
    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
