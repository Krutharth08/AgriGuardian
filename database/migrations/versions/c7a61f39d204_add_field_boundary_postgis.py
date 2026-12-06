"""add PostGIS field boundaries

Revision ID: c7a61f39d204
Revises: b234cf60d817
Create Date: 2026-10-07 18:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from database.geometry import Polygon4326


revision: str = "c7a61f39d204"
down_revision: Union[str, Sequence[str], None] = "b234cf60d817"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # A fresh database has no PostGIS types until the extension is enabled.
    # IF NOT EXISTS keeps this a no-op on databases that already have it.
    # Downgrade intentionally leaves the extension installed because other
    # schemas or tools may depend on it.
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.add_column("fields", sa.Column("boundary", Polygon4326(), nullable=True))
    op.create_index("ix_fields_boundary_gist", "fields", ["boundary"], postgresql_using="gist")


def downgrade() -> None:
    op.drop_index("ix_fields_boundary_gist", table_name="fields")
    op.drop_column("fields", "boundary")
