"""add soil_checks and agronomist_profiles (Agronomist Connect directory)

Additive only: two new tables. Downgrade drops exactly these two tables and refuses if either holds rows,
so farmer soil checks and agronomist listings are never erased by a downgrade.

Revision ID: a9e4c7d21b53
Revises: d7f3a1c9e260
Create Date: 2026-12-21 10:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a9e4c7d21b53"
down_revision: Union[str, Sequence[str], None] = "d7f3a1c9e260"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "soil_checks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("field_id", sa.Uuid(), sa.ForeignKey("fields.id", ondelete="SET NULL"), nullable=True),
        sa.Column("photo_path", sa.String(500), nullable=True),
        sa.Column("soil_type", sa.String(20), nullable=False),
        sa.Column("soil_type_source", sa.String(20), nullable=False, server_default="farmer"),
        sa.Column("season", sa.String(10), nullable=False),
        sa.Column("previous_crop", sa.String(40), nullable=True),
        sa.Column("ph", sa.Float(), nullable=True),
        sa.Column("ec_ds_m", sa.Float(), nullable=True),
        sa.Column("organic_carbon_pct", sa.Float(), nullable=True),
        sa.Column("nitrogen_kg_ha", sa.Float(), nullable=True),
        sa.Column("phosphorus_kg_ha", sa.Float(), nullable=True),
        sa.Column("potassium_kg_ha", sa.Float(), nullable=True),
        sa.Column("recommendations", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("soil_type IN ('alluvial', 'black', 'red_yellow', 'laterite', 'arid')", name="ck_soil_checks_soil_type"),
        sa.CheckConstraint("season IN ('kharif', 'rabi', 'zaid')", name="ck_soil_checks_season"),
        sa.CheckConstraint("soil_type_source IN ('farmer')", name="ck_soil_checks_soil_type_source"),
        sa.CheckConstraint("ph IS NULL OR (ph >= 0 AND ph <= 14)", name="ck_soil_checks_ph"),
    )
    op.create_index("ix_soil_checks_owner_id", "soil_checks", ["owner_id"])
    op.create_index("ix_soil_checks_field_id", "soil_checks", ["field_id"])
    op.create_index("ix_soil_checks_created_at", "soil_checks", ["created_at"])

    op.create_table(
        "agronomist_profiles",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("full_name", sa.String(150), nullable=False),
        sa.Column("qualification", sa.String(200), nullable=False),
        sa.Column("organisation", sa.String(200), nullable=False),
        sa.Column("credential_note", sa.Text(), nullable=False),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("whatsapp", sa.String(20), nullable=True),
        sa.Column("languages", sa.JSON(), nullable=False),
        sa.Column("crops", sa.JSON(), nullable=False),
        sa.Column("district", sa.String(100), nullable=False),
        sa.Column("state", sa.String(100), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("available_hours", sa.String(200), nullable=False),
        sa.Column("consent_to_share_contact", sa.Boolean(), nullable=False),
        sa.Column("verification_status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column("verification_note", sa.Text(), nullable=True),
        sa.Column("verified_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", name="uq_agronomist_profiles_user_id"),
        sa.CheckConstraint("verification_status IN ('PENDING', 'VERIFIED', 'REJECTED', 'SUSPENDED')",
                           name="ck_agronomist_profiles_verification_status"),
        sa.CheckConstraint("consent_to_share_contact", name="ck_agronomist_profiles_consent"),
    )
    op.create_index("ix_agronomist_profiles_district", "agronomist_profiles", ["district"])
    op.create_index("ix_agronomist_profiles_state", "agronomist_profiles", ["state"])
    op.create_index("ix_agronomist_profiles_verification_status", "agronomist_profiles", ["verification_status"])


def downgrade() -> None:
    bind = op.get_bind()
    for table in ("soil_checks", "agronomist_profiles"):
        if bind.execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})")).scalar():
            raise RuntimeError(f"Refusing to downgrade: {table} contains records. Export them first.")
    op.drop_index("ix_agronomist_profiles_verification_status", table_name="agronomist_profiles")
    op.drop_index("ix_agronomist_profiles_state", table_name="agronomist_profiles")
    op.drop_index("ix_agronomist_profiles_district", table_name="agronomist_profiles")
    op.drop_table("agronomist_profiles")
    op.drop_index("ix_soil_checks_created_at", table_name="soil_checks")
    op.drop_index("ix_soil_checks_field_id", table_name="soil_checks")
    op.drop_index("ix_soil_checks_owner_id", table_name="soil_checks")
    op.drop_table("soil_checks")
