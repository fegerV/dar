"""Enforce unique payment idempotency keys per user.

Revision ID: 037_payment_idempotency_unique
Revises: 036_generation_idempotency
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "037_payment_idempotency_unique"
down_revision: str | None = "036_generation_idempotency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | None = None

CONSTRAINT_NAME = "uq_payments_user_idempotency_key"


def _dedupe_payment_keys(bind: sa.Connection) -> None:
    """Clear all but the latest idempotency_key per (user_id, key).

    Historical retries created multiple payments with the same client key.
    Setting older rows' key to NULL preserves the payment rows and their ledger
    history while leaving only the newest attempt bound to the client key.
    """
    bind.execute(
        sa.text(
            """
            UPDATE payments
            SET idempotency_key = NULL
            WHERE id IN (
                SELECT id FROM (
                    SELECT id,
                           ROW_NUMBER() OVER (
                               PARTITION BY user_id, idempotency_key
                               ORDER BY created_at DESC, id DESC
                           ) AS rn
                    FROM payments
                    WHERE idempotency_key IS NOT NULL
                ) ranked
                WHERE ranked.rn > 1
            )
            """
        )
    )


def upgrade() -> None:
    _dedupe_payment_keys(op.get_bind())
    op.create_index(
        CONSTRAINT_NAME,
        "payments",
        ["user_id", "idempotency_key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(CONSTRAINT_NAME, table_name="payments")
