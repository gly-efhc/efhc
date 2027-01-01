"""Explicit additive economy schema upgrades, preserving frozen 0001.

Never called by API/scheduler startup. No re-stamping, table drops,
or edits to existing tables. CLI requires exact Neon TEST identity and
explicit --apply; an isolated PG fixture calls the lower-level verifier.
"""
from __future__ import annotations

import argparse
import importlib
import os
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection, make_url

_SCHEMA = "efhc_core"
_TABLE = "economy_monthly_snapshot"
_PROBE = "efhc_monthly_contract_probe"
_LOCK = 386924107651
# Same already-public TEST identity enforced by demo_backend.schema.
_TEST_IDENTITY = ("noisy-lake-52210282", "br-dawn-hill-bj0y46s0", "neondb")


def _frozen_table(name: str = _TABLE) -> sa.Table:
    if name == "economy_daily_snapshot":
        return _daily_table()
    module = importlib.import_module(
        "migrations.versions.0001_initial_release_schema"
    )
    metadata = getattr(module, "RELEASE_METADATA")
    if not isinstance(metadata, sa.MetaData):
        raise RuntimeError("MONTHLY_FROZEN_METADATA_MISSING")
    return metadata.tables[f"{_SCHEMA}.{name}"]


def _daily_table() -> sa.Table:
    """Forward-only frozen aggregate table, separate from 0001."""
    return sa.Table(
        "economy_daily_snapshot", sa.MetaData(),
        sa.Column("day_start", sa.Date(), primary_key=True, nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("coverage", sa.String(24), nullable=True),
        sa.Column("flows", JSONB(none_as_null=True), nullable=True),
        sa.Column("stock_as_of", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pending_held_as_of", sa.DateTime(timezone=True),
                  nullable=True),
        sa.Column("stocks", JSONB(none_as_null=True), nullable=True),
        sa.CheckConstraint(
            "(flows IS NULL AND computed_at IS NULL "
            "AND coverage IS NULL) "
            "OR (flows IS NOT NULL AND computed_at IS NOT NULL "
            "AND coverage IS NOT NULL AND jsonb_typeof(flows)='object' "
            "AND coverage IN ('retained_verified', "
            "'expired_possible'))",
            name="ck_economy_daily_flows",
        ),
        sa.CheckConstraint(
            "(stocks IS NULL AND stock_as_of IS NULL) OR "
            "(stocks IS NOT NULL AND stock_as_of IS NOT NULL "
            "AND jsonb_typeof(stocks)='object' "
            "AND (stock_as_of AT TIME ZONE 'UTC')::date = day_start)",
            name="ck_economy_daily_stocks",
        ),
        schema=_SCHEMA,
    )


def _physical_signature(
    conn: Connection, *, schema: str, name: str
) -> tuple[Any, ...]:
    # Compare actual PostgreSQL-canonical column/default/check semantics
    # to a temporary reference compiled from frozen 0001. No data copied.
    columns = conn.execute(sa.text("""
        SELECT a.attname, format_type(a.atttypid,a.atttypmod),
               a.attnotnull, pg_get_expr(d.adbin,d.adrelid),
               a.attidentity, a.attgenerated
        FROM pg_attribute a
        LEFT JOIN pg_attrdef d
          ON d.adrelid=a.attrelid AND d.adnum=a.attnum
        WHERE a.attrelid=to_regclass(:qualified) AND a.attnum>0
          AND NOT a.attisdropped
        ORDER BY a.attnum
    """), {"qualified": f"{schema}.{name}"}).all()
    constraints = conn.execute(sa.text("""
        SELECT contype, pg_get_constraintdef(oid), convalidated
          FROM pg_constraint
         WHERE conrelid=to_regclass(:qualified)
         ORDER BY contype, pg_get_constraintdef(oid)
    """), {"qualified": f"{schema}.{name}"}).all()
    indexes = conn.execute(sa.text("""
        SELECT i.indisprimary, i.indisunique, i.indisvalid,
               pg_get_indexdef(i.indexrelid, 1, true)
          FROM pg_index i
         WHERE i.indrelid=to_regclass(:qualified)
         ORDER BY i.indisprimary, i.indisunique, i.indisvalid,
                  pg_get_indexdef(i.indexrelid, 1, true)
    """), {"qualified": f"{schema}.{name}"}).all()
    return tuple(columns), tuple(constraints), tuple(indexes)


def _ensure_schema(conn: Connection, name: str) -> bool:
    """Explicitly add one frozen table to a stamped pre-release database."""
    if conn.dialect.name != "postgresql" or not conn.in_transaction():
        raise RuntimeError("MONTHLY_POSTGRES_TRANSACTION_REQUIRED")
    versions = conn.execute(sa.text(
        "SELECT version_num FROM efhc_core.alembic_version"
    )).scalars().all()
    if versions != ["0001"]:
        raise RuntimeError("MONTHLY_0001_STAMP_REQUIRED")
    conn.execute(sa.text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK})
    table = _frozen_table(name)
    present = sa.inspect(conn).has_table(name, schema=_SCHEMA)
    if not present:
        table.create(conn, checkfirst=False)

    # Temporary relation is session-local, removed explicitly and on
    # transaction end. It cannot change persistent schema on re-run.
    ddl = str(sa.schema.CreateTable(table).compile(dialect=conn.dialect))
    source = f"CREATE TABLE {_SCHEMA}.{name}"
    if ddl.count(source) != 1:
        raise RuntimeError("MONTHLY_FROZEN_DDL_UNEXPECTED")
    probe_ddl = ddl.replace(source, f"CREATE TEMP TABLE {_PROBE}", 1)
    conn.exec_driver_sql(probe_ddl.strip() + " ON COMMIT DROP")
    actual = _physical_signature(conn, schema=_SCHEMA, name=name)
    expected = _physical_signature(conn, schema="pg_temp", name=_PROBE)
    # PK/check names are independently fixed by the frozen schema.
    checks = sa.inspect(conn).get_check_constraints(
        name, schema=_SCHEMA
    )
    expected_names = {
        str(item.name) for item in table.constraints
        if isinstance(item, sa.CheckConstraint)
    }
    if actual != expected or {str(item["name"]) for item in checks} != expected_names:
        raise RuntimeError("MONTHLY_SCHEMA_MISMATCH")
    conn.exec_driver_sql("DROP TABLE pg_temp.efhc_monthly_contract_probe")
    return not present


def ensure_monthly_schema(conn: Connection) -> bool:
    return _ensure_schema(conn, _TABLE)


def ensure_daily_schema(conn: Connection) -> bool:
    return _ensure_schema(conn, "economy_daily_snapshot")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", required=True)
    parser.add_argument("--expect-project", required=True)
    parser.add_argument("--expect-branch", required=True)
    parser.add_argument("--expect-database", required=True)
    args = parser.parse_args()
    raw = os.environ.get("SYNC_DATABASE_URL", "")
    expected = (args.expect_project, args.expect_branch, args.expect_database)
    if not raw or expected != _TEST_IDENTITY:
        raise RuntimeError("MONTHLY_EXACT_TEST_TARGET_REQUIRED")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg", "postgresql+psycopg2"}:
        raise RuntimeError("MONTHLY_SYNC_POSTGRES_REQUIRED")
    engine = sa.create_engine(url)
    try:
        with engine.begin() as conn:
            identity = conn.execute(sa.text("""
                SELECT current_setting('neon.project_id',true),
                       current_setting('neon.branch_id',true),
                       current_database()
            """)).one()
            if tuple(identity) != expected:
                raise RuntimeError("MONTHLY_TEST_TARGET_MISMATCH")
            changed = ensure_monthly_schema(conn)
            changed = ensure_daily_schema(conn) or changed
        print("economy schema: created" if changed
              else "economy schema: verified, no-op")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
