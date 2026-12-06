"""add archive timestamps to farms and fields

Archiving lets a farmer hide a farm or field without deleting the analyses,
actions and outcomes recorded against it. Existing rows stay active (NULL).

Revision ID: a7d3e9b1c540
Revises: e583da91c402
Create Date: 2026-11-24 01:30:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a7d3e9b1c540"
down_revision: Union[str, Sequence[str], None] = "e583da91c402"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("farms", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("fields", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    # Only the archive timestamps are removed; archived farms and fields
    # become visible again, and no farm, field or history rows are deleted.
    op.drop_column("fields", "archived_at")
    op.drop_column("farms", "archived_at")
