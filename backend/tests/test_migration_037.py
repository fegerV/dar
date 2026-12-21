"""Regression test for migration 037 on databases with duplicate payment keys."""

import importlib.util
from datetime import datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "migrations"
    / "versions"
    / "037_payment_idempotency_unique.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location("migration_037", MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _make_db(engine):
    metadata = sa.MetaData()
    payments = sa.Table(
        "payments",
        metadata,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("project_id", sa.String(36)),
        sa.Column("idempotency_key", sa.Text),
        sa.Column("created_at", sa.DateTime, nullable=False),
    )
    metadata.create_all(engine)
    return payments


def test_upgrade_cleans_duplicate_idempotency_keys():
    engine = sa.create_engine("sqlite:///:memory:")
    payments = _make_db(engine)
    migration = _load_migration()

    with engine.begin() as conn:
        conn.execute(
            payments.insert(),
            [
                {
                    "id": "old",
                    "user_id": "u1",
                    "project_id": "p1",
                    "idempotency_key": "checkout:u1:p1",
                    "created_at": datetime(2026, 1, 1),
                },
                {
                    "id": "latest",
                    "user_id": "u1",
                    "project_id": "p1",
                    "idempotency_key": "checkout:u1:p1",
                    "created_at": datetime(2026, 1, 2),
                },
                {
                    "id": "other-user",
                    "user_id": "u2",
                    "project_id": "p2",
                    "idempotency_key": "checkout:u1:p1",
                    "created_at": datetime(2026, 1, 1),
                },
                {
                    "id": "nullable",
                    "user_id": "u1",
                    "project_id": "p3",
                    "idempotency_key": None,
                    "created_at": datetime(2026, 1, 1),
                },
            ],
        )

    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            migration.upgrade()

    with engine.connect() as conn:
        rows = dict(
            conn.execute(sa.select(payments.c.id, payments.c.idempotency_key)).all()
        )
        assert rows["latest"] == "checkout:u1:p1"
        assert rows["old"] is None
        assert rows["other-user"] == "checkout:u1:p1"
        assert rows["nullable"] is None

    with pytest.raises(sa.exc.IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                payments.insert().values(
                    id="dup",
                    user_id="u1",
                    project_id="p4",
                    idempotency_key="checkout:u1:p1",
                    created_at=datetime(2026, 1, 3),
                )
            )
