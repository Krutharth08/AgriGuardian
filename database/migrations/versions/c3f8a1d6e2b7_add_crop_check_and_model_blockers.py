"""add analysis crop check and record why planned models are blocked

- analyses.crop_check (JSON, nullable): optional Crop Validator output. Existing
  rows stay NULL ("not checked").
- model_registry: planned models that cannot be trained from the available
  labelled data are marked BLOCKED_NO_DATA with the data they need; the Crop
  Validator entry records its artifact. Downgrade restores the seeded values.

Revision ID: c3f8a1d6e2b7
Revises: a7d3e9b1c540
Create Date: 2026-11-24 14:30:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c3f8a1d6e2b7"
down_revision: Union[str, Sequence[str], None] = "a7d3e9b1c540"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BLOCKED = {
    "pest_detector": "Needs bounding-box annotations of pests; current data has image-level labels only. Pest identification is covered by the condition classifier.",
    "disease_detector": "Needs bounding-box annotations of lesions; current data has image-level labels only. Disease identification is covered by the condition classifier.",
    "weed_detector": "Needs labelled weed images or boxes; none are available.",
    "water_stress": "Needs images labelled for water stress (with field moisture context); none are available.",
    "nutrient_stress": "Needs labelled deficiency images; only 46 exist across six nutrients, too few to train.",
    "disease_risk": "Needs historical weather from a configured provider plus recorded disease outcomes per field.",
    "yield_prediction": "Needs recorded harvest yields per crop cycle; the app has not collected these yet.",
    "loss_estimation": "Needs recorded yield losses linked to observations; not collected yet.",
    "treatment_response": "Needs recorded actions with follow-up outcomes; the app collects these, but none exist yet.",
}

registry = sa.table(
    "model_registry",
    sa.column("model_key", sa.String()),
    sa.column("status", sa.String()),
    sa.column("artifact_path", sa.Text()),
    sa.column("metadata_json", sa.JSON()),
)


def upgrade() -> None:
    op.add_column("analyses", sa.Column("crop_check", sa.JSON(), nullable=True))
    for key, reason in BLOCKED.items():
        op.execute(
            registry.update()
            .where(registry.c.model_key == key, registry.c.status == "PLANNED")
            .values(status="BLOCKED_NO_DATA", metadata_json={"blocked_reason": reason})
        )
    op.execute(
        registry.update()
        .where(registry.c.model_key == "crop_validator")
        .values(artifact_path="models/vision/crop_validator/v1/best.pth",
                metadata_json={"note": "Identifies the crop in a photo to flag mismatches with the selected crop cycle. Enabled only when it meets its pre-registered release bar."})
    )


def downgrade() -> None:
    for key in BLOCKED:
        op.execute(
            registry.update()
            .where(registry.c.model_key == key, registry.c.status == "BLOCKED_NO_DATA")
            .values(status="PLANNED", metadata_json={})
        )
    op.execute(registry.update().where(registry.c.model_key == "crop_validator").values(artifact_path=None, metadata_json={}))
    op.drop_column("analyses", "crop_check")
