"""Add updated_at to ab_test_results and ledger_transactions.

Both models inherit TimestampMixin (which declares updated_at NOT NULL), but
migrations 024 and 030 created these tables without the column. On PostgreSQL
every ORM SELECT from these tables fails with "column does not exist".

Revision ID: 038_add_updated_at_to_results_and_ledger
Revises: 037_payment_idempotency_unique
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "038_add_updated_at_to_results_and_ledger"
down_revision: str | None = "037_payment_idempotency_unique"
branch_labels: str | Sequence[str] | None = None
depends_on: str | None = None

TABLES = ("ab_test_results", "ledger_transactions")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(
            table,
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_column(table, "updated_at")
