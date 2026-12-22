"""Ensure ORM models match the schema produced by Alembic migrations.

Integration tests build their schema via ``Base.metadata.create_all`` on SQLite,
so a model that declares a column missing from the migration chain (or uses an
incompatible type) passes CI but breaks at runtime on PostgreSQL. This test
compares the ORM metadata with the offline SQL emitted by ``alembic upgrade head``.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

from sqlalchemy import Boolean
from sqlalchemy.dialects import postgresql

from app.main import app as _app  # noqa: F401 - imports every router and model
from app.models.base import Base

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _migration_ddl() -> str:
    # Run Alembic in a subprocess with a PostgreSQL URL so offline SQL renders
    # PostgreSQL DDL without touching the in-memory SQLite settings of the tests.
    env = os.environ.copy()
    env["PYTHONPATH"] = ""
    env["DATABASE_URL"] = "postgresql+asyncpg://test:test@localhost:5432/test_db"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def _parse_columns(ddl: str) -> dict[str, dict[str, str]]:
    tables: dict[str, dict[str, str]] = {}
    current: str | None = None
    for line in ddl.splitlines():
        create = re.match(r"CREATE TABLE (\w+) \(", line)
        if create:
            current = create.group(1)
            tables[current] = {}
            continue
        if current is not None and line.startswith(")"):
            current = None
            continue
        if current is not None:
            stmt = line.strip().rstrip(",")
            if not stmt or stmt.startswith(
                ("CONSTRAINT", "PRIMARY KEY", "FOREIGN KEY", "UNIQUE", "CHECK")
            ):
                continue
            parts = stmt.split()
            if len(parts) >= 2:
                tables[current][parts[0]] = " ".join(parts[1:]).upper()
        alter = re.match(r"ALTER TABLE (\w+) ADD COLUMN (\w+) (.+?);", line.strip())
        if alter:
            tables.setdefault(alter.group(1), {})[alter.group(2)] = alter.group(3).upper()
    return tables


def _type_family(ddl_type: str) -> str:
    # Ignore DEFAULT literals such as '[]' or '{}' when classifying the column type.
    t = ddl_type.upper().split(" DEFAULT ")[0].strip()
    if "[]" in t or "ARRAY" in t:
        return "ARRAY"
    if "SERIAL" in t or "INTEGER" in t or "BIGINT" in t or "SMALLINT" in t:
        return "INT"
    if "BOOL" in t:
        return "BOOL"
    if "JSON" in t:
        return "JSON"
    if "TIMESTAMP" in t:
        return "TIMESTAMP"
    if "NUMERIC" in t or "DECIMAL" in t:
        return "NUMERIC"
    if "UUID" in t:
        return "UUID"
    if "VARCHAR" in t or "CHARACTER VARYING" in t:
        return "VARCHAR"
    if "TEXT" in t:
        return "TEXT"
    if "DATE" in t:
        return "DATE"
    return t.split("(")[0].split()[0]


def test_orm_columns_exist_in_migration_schema() -> None:
    ddl_columns = _parse_columns(_migration_ddl())
    missing: list[str] = []
    for table_name, table in sorted(Base.metadata.tables.items()):
        actual = ddl_columns.get(table_name, {})
        for column in table.columns:
            if column.name not in actual:
                missing.append(f"{table_name}.{column.name}")
    assert not missing, f"Model columns absent from migrations: {missing}"


def test_orm_column_types_match_migration_schema() -> None:
    ddl_columns = _parse_columns(_migration_ddl())
    mismatches: list[str] = []
    for table_name, table in sorted(Base.metadata.tables.items()):
        actual = ddl_columns.get(table_name, {})
        for column in table.columns:
            if column.name not in actual:
                continue  # reported by the column-existence test
            orm_type = str(column.type.compile(dialect=postgresql.dialect())).upper()
            ddl_type = actual[column.name]
            orm_family, ddl_family = _type_family(orm_type), _type_family(ddl_type)
            # conftest replaces PG JSONB/ARRAY with generic JSON on the shared
            # metadata for SQLite, so JSON in the ORM can back any of those.
            if orm_family == "JSON" and ddl_family in {"JSON", "ARRAY"}:
                continue
            if orm_family != ddl_family:
                mismatches.append(
                    f"{table_name}.{column.name}: ORM={orm_type}, DDL={ddl_type}"
                )
    assert not mismatches, f"Model/migration type mismatches: {mismatches}"


def test_boolean_orm_columns_declare_boolean_type() -> None:
    """``Mapped[bool]`` must use ``Boolean`` so SQLAlchemy binds bools, not ints."""
    bad: list[str] = []
    for table_name, table in sorted(Base.metadata.tables.items()):
        for column in table.columns:
            if isinstance(column.type, Boolean):
                continue
            if hasattr(column.type, "python_type"):
                try:
                    if column.type.python_type is bool:
                        bad.append(f"{table_name}.{column.name}={column.type}")
                except NotImplementedError:
                    continue
    assert not bad, f"Boolean-mapped columns with non-Boolean SQL type: {bad}"


def _parse_foreign_keys(ddl: str) -> set[tuple[str, str, str, str]]:
    fks: set[tuple[str, str, str, str]] = set()
    current: str | None = None
    for line in ddl.splitlines():
        create = re.match(r"CREATE TABLE (\w+) \(", line)
        if create:
            current = create.group(1)
        elif current is not None and line.startswith(")"):
            current = None
        if current is not None:
            for col, ref_table, ref_col in re.findall(
                r"FOREIGN KEY\((\w+)\) REFERENCES (\w+) \((\w+)\)", line
            ):
                fks.add((current, col, ref_table, ref_col))
        alter = re.match(
            r"ALTER TABLE (\w+) ADD CONSTRAINT \w+ FOREIGN KEY\((\w+)\) REFERENCES (\w+) \((\w+)\)",
            line.strip(),
        )
        if alter:
            fks.add((alter.group(1), alter.group(2), alter.group(3), alter.group(4)))
    return fks


def test_orm_foreign_keys_exist_in_migration_schema() -> None:
    """ORM ForeignKey declarations must be enforced by PostgreSQL DDL.

    Without the DB constraint, deleting a referenced row leaves dangling IDs and
    ``relationship()`` loads / ``ON DELETE CASCADE`` no longer behave as declared.
    """
    ddl_fks = _parse_foreign_keys(_migration_ddl())
    orm_fks = {
        (
            fk.parent.table.name,
            fk.parent.name,
            fk.column.table.name,
            fk.column.name,
        )
        for table in Base.metadata.tables.values()
        for fk in table.foreign_keys
    }
    missing = sorted(orm_fks - ddl_fks)
    assert not missing, f"ORM foreign keys absent from migrations: {missing}"


def test_revision_ids_fit_alembic_version_column() -> None:
    """``alembic_version.version_num`` is VARCHAR(32); long revision IDs fail on PG."""
    ddl_columns = _parse_columns(_migration_ddl())
    version_type = ddl_columns["alembic_version"]["version_num"]
    match = re.search(r"VARCHAR\((\d+)\)", version_type)
    assert match, f"Unexpected version_num type: {version_type}"
    limit = int(match.group(1))
    too_long = [
        path.name
        for path in (BACKEND_ROOT / "migrations" / "versions").glob("*.py")
        if (rev := re.search(r'^revision(?:: str)? = "([^"]+)"', path.read_text(encoding="utf-8"), re.M))
        and len(rev.group(1)) > limit
    ]
    assert not too_long, f"Revision IDs longer than {limit} chars: {too_long}"
