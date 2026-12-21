"""Enforce unique payment idempotency keys per user.

Revision ID: 037_payment_idempotency_unique
Revises: 036_generation_idempotency
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "037_payment_idempotency_unique"
down_revision: str | None = "036_generation_idempotency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_payments_user_idempotency_key",
        "payments",
        ["user_id", "idempotency_key"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_payments_user_idempotency_key", "payments", type_="unique"
    )
