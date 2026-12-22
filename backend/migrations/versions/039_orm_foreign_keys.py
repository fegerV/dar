"""Add foreign keys declared by ORM models but omitted from initial migrations.

``RecipientAsset.asset_id`` and ``LabPhoto.scenario_code`` declare ``ForeignKey``
in the ORM, so ``relationship()`` and ``ON DELETE`` cascades assume the DB
constraint exists. On PostgreSQL the migration chain never created them, which
leaves dangling references when a referenced asset or scenario is deleted.

Revision ID: 039_orm_foreign_keys
Revises: 038_updated_at_results_ledger
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "039_orm_foreign_keys"
down_revision: str | None = "038_updated_at_results_ledger"
branch_labels: str | Sequence[str] | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Remove or neutralise any pre-existing dangling rows before enforcing FKs.
    op.execute(
        "DELETE FROM recipient_assets "
        "WHERE asset_id NOT IN (SELECT id FROM assets)"
    )
    op.execute(
        "UPDATE lab_photos SET scenario_code = NULL "
        "WHERE scenario_code IS NOT NULL "
        "AND scenario_code NOT IN (SELECT code FROM lab_scenarios)"
    )
    op.create_foreign_key(
        "fk_recipient_assets_asset_id",
        "recipient_assets",
        "assets",
        ["asset_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_lab_photos_scenario_code",
        "lab_photos",
        "lab_scenarios",
        ["scenario_code"],
        ["code"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_lab_photos_scenario_code", "lab_photos", type_="foreignkey")
    op.drop_constraint(
        "fk_recipient_assets_asset_id", "recipient_assets", type_="foreignkey"
    )
