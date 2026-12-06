"""add a data-backed crop catalog and crop-cycle growth stage

Revision ID: e20b6413da31
Revises: d14c932b7a10
Create Date: 2026-10-07 13:00:00.000000
"""
from datetime import datetime, timezone
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e20b6413da31"
down_revision: Union[str, Sequence[str], None] = "d14c932b7a10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


CROPS = [
    ("rice", "Rice", ["Paddy"]),
    ("maize", "Maize", []),
    ("wheat", "Wheat", []),
    ("cotton", "Cotton", []),
    ("chilli", "Chilli", ["Chili"]),
    ("tomato", "Tomato", []),
    ("potato", "Potato", []),
    ("onion", "Onion", []),
    ("mustard", "Mustard", []),
    ("groundnut", "Groundnut", []),
    ("soybean", "Soybean", []),
    ("chickpea", "Chickpea", ["Gram"]),
    ("pigeon-pea", "Pigeon Pea", ["Arhar", "Red Gram"]),
    ("peas", "Peas", []),
    ("bhindi", "Bhindi", ["Okra"]),
    ("sugarcane", "Sugarcane", []),
    ("pearl-millet", "Pearl Millet", ["Bajra"]),
    ("sorghum", "Sorghum", ["Jowar"]),
    ("turmeric", "Turmeric", []),
    ("cumin", "Cumin", []),
    ("sesame", "Sesame", []),
    ("moong", "Moong", []),
    ("urad", "Urad", []),
    ("other", "Other", []),
]
STAGES = ["not_recorded", "sowing", "emergence", "vegetative", "flowering", "fruiting", "maturity", "harvested"]


def upgrade() -> None:
    op.create_table(
        "crops",
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("aliases", sa.JSON(), nullable=False),
        sa.Column("growth_stages", sa.JSON(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("slug"),
        sa.UniqueConstraint("name"),
    )
    crops = sa.table(
        "crops",
        sa.column("slug", sa.String), sa.column("name", sa.String),
        sa.column("aliases", sa.JSON), sa.column("growth_stages", sa.JSON),
        sa.column("active", sa.Boolean), sa.column("created_at", sa.DateTime(timezone=True)),
    )
    now = datetime.now(timezone.utc)
    op.bulk_insert(crops, [
        {"slug": slug, "name": name, "aliases": aliases, "growth_stages": STAGES, "active": True, "created_at": now}
        for slug, name, aliases in CROPS
    ])
    op.add_column("crop_cycles", sa.Column("growth_stage", sa.String(length=80), nullable=True))
    op.execute("UPDATE crop_cycles SET growth_stage = 'not_recorded' WHERE growth_stage IS NULL")
    op.alter_column("crop_cycles", "growth_stage", nullable=False, server_default="not_recorded")
    op.execute("UPDATE crop_cycles SET status = upper(status)")


def downgrade() -> None:
    op.drop_column("crop_cycles", "growth_stage")
    op.drop_table("crops")
