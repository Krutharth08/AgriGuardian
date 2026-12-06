"""add extensible model registry

Revision ID: d34f7e91ac20
Revises: c12b84d9e607
Create Date: 2026-10-07 16:20:00.000000
"""
from datetime import datetime, timezone
from typing import Sequence, Union
from uuid import uuid4

from alembic import op
import sqlalchemy as sa


revision: str = "d34f7e91ac20"
down_revision: Union[str, Sequence[str], None] = "c12b84d9e607"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MODELS = [
    ("health_gate", "Health Gate", "NOT_DEPLOYED"),
    ("condition_classifier", "Condition Classifier", "NOT_DEPLOYED"),
    ("crop_validator", "Crop Validator", "PLANNED"),
    ("pest_detector", "Pest Detector", "PLANNED"),
    ("disease_detector", "Disease Detector", "PLANNED"),
    ("weed_detector", "Weed Detector", "PLANNED"),
    ("water_stress", "Water Stress", "PLANNED"),
    ("nutrient_stress", "Nutrient Stress", "PLANNED"),
    ("disease_risk", "Disease Risk", "PLANNED"),
    ("yield_prediction", "Yield Prediction", "PLANNED"),
    ("loss_estimation", "Loss Estimation", "PLANNED"),
    ("treatment_response", "Treatment Response", "PLANNED"),
]


def upgrade() -> None:
    op.create_table(
        "model_registry",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("model_key", sa.String(length=80), nullable=False),
        sa.Column("display_name", sa.String(length=150), nullable=False),
        sa.Column("status", sa.String(length=30), server_default="PLANNED", nullable=False),
        sa.Column("version", sa.String(length=80), nullable=True),
        sa.Column("artifact_path", sa.Text(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("model_key"),
    )
    op.create_index("ix_model_registry_model_key", "model_registry", ["model_key"])
    now = datetime.now(timezone.utc)
    table = sa.table(
        "model_registry",
        sa.column("id", sa.Uuid()), sa.column("model_key", sa.String()),
        sa.column("display_name", sa.String()), sa.column("status", sa.String()),
        sa.column("metadata_json", sa.JSON()), sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    op.bulk_insert(table, [
        {"id": uuid4(), "model_key": key, "display_name": name, "status": status, "metadata_json": {}, "created_at": now, "updated_at": now}
        for key, name, status in MODELS
    ])


def downgrade() -> None:
    op.drop_index("ix_model_registry_model_key", table_name="model_registry")
    op.drop_table("model_registry")
