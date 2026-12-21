"""Add durable idempotency key for generation requests.

Revision ID: 036_generation_idempotency
Revises: 035_two_factor_and_idempotency
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "036_generation_idempotency"
down_revision: str | None = "035_two_factor_and_idempotency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "generations",
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
    )
    op.create_index(
        "ix_generations_idempotency_key", "generations", ["idempotency_key"], unique=False
    )
    op.add_column(
        "payments",
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="RUB"),
    )


def downgrade() -> None:
    op.drop_column("payments", "currency")
    op.drop_index("ix_generations_idempotency_key", table_name="generations")
    op.drop_column("generations", "idempotency_key")
