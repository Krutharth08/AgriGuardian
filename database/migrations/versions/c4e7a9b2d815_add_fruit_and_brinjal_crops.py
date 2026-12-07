"""add Banana, Mango, Papaya and Brinjal to the crop catalog (the AI detects their diseases)

Additive: inserts four crop rows. Downgrade deletes exactly these rows, and refuses if any crop cycle uses them.

Revision ID: c4e7a9b2d815
Revises: b9d4e6f1a2c3
Create Date: 2026-12-08 00:30:00.000000
"""
from datetime import datetime, timezone
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c4e7a9b2d815"
down_revision: Union[str, Sequence[str], None] = "b9d4e6f1a2c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CROPS = [("banana", "Banana", []), ("mango", "Mango", []), ("papaya", "Papaya", []), ("brinjal", "Brinjal", ["Eggplant", "Baingan"])]
STAGES = ["not_recorded", "sowing", "emergence", "vegetative", "flowering", "fruiting", "maturity", "harvested"]


def upgrade() -> None:
    crops = sa.table("crops", sa.column("slug", sa.String), sa.column("name", sa.String), sa.column("aliases", sa.JSON),
                     sa.column("growth_stages", sa.JSON), sa.column("active", sa.Boolean), sa.column("created_at", sa.DateTime(timezone=True)))
    existing = {row[0] for row in op.get_bind().execute(sa.text("SELECT name FROM crops"))}
    now = datetime.now(timezone.utc)
    rows = [{"slug": slug, "name": name, "aliases": aliases, "growth_stages": STAGES, "active": True, "created_at": now}
            for slug, name, aliases in CROPS if name not in existing]
    if rows:
        op.bulk_insert(crops, rows)


def downgrade() -> None:
    names = [name for _, name, _ in CROPS]
    used = op.get_bind().execute(sa.text("SELECT count(*) FROM crop_cycles WHERE crop_name = ANY(:names)"), {"names": names}).scalar()
    if used:
        raise RuntimeError("Crop cycles use these crops; archive or change them before downgrading.")
    op.execute(sa.text("DELETE FROM crops WHERE slug IN ('banana', 'mango', 'papaya', 'brinjal')"))
