"""Owner-scoped additive TON credential schema; never runtime DDL."""
from __future__ import annotations

import argparse
import os
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, make_url

_SCHEMA = "efhc_core"
_TABLE = "ton_provider_credentials"
_PROBE = "efhc_ton_credential_probe"
_LOCK = 386924107651
_TEST_IDENTITY = (
    "noisy-lake-52210282", "br-dawn-hill-bj0y46s0", "neondb"
)


def _frozen_table() -> sa.Table:
    return sa.Table(
        _TABLE, sa.MetaData(),
        sa.Column(
            "provider", sa.String(16), primary_key=True,
            nullable=False,
        ),
        sa.Column("encrypted_api_key", sa.Text(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True),
            nullable=False, server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "provider IN ('tonapi','toncenter')",
            name="ck_ton_provider_credentials_provider",
        ),
        schema=_SCHEMA,
    )


def _physical_signature(
    conn: Connection, *, schema: str, name: str
) -> tuple[Any, ...]:
    # Compare actual PostgreSQL-canonical column/default/check semantics
    # to a temporary reference from the forward-only contract.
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


def ensure_ton_credentials_schema(conn: Connection) -> bool:
    if conn.dialect.name != "postgresql" or not conn.in_transaction():
        raise RuntimeError(
            "TON_CREDENTIAL_POSTGRES_TRANSACTION_REQUIRED"
        )
    versions = conn.execute(sa.text(
        "SELECT version_num FROM efhc_core.alembic_version"
    )).scalars().all()
    if versions != ["0001"]:
        raise RuntimeError("TON_CREDENTIAL_0001_STAMP_REQUIRED")
    conn.execute(sa.text(
        "SELECT pg_advisory_xact_lock(:key)"
    ), {"key": _LOCK})
    table = _frozen_table()
    present = sa.inspect(conn).has_table(_TABLE, schema=_SCHEMA)
    if not present:
        table.create(conn, checkfirst=False)
    ddl = str(sa.schema.CreateTable(table).compile(
        dialect=conn.dialect
    ))
    source = f"CREATE TABLE {_SCHEMA}.{_TABLE}"
    if ddl.count(source) != 1:
        raise RuntimeError("TON_CREDENTIAL_FROZEN_DDL_UNEXPECTED")
    probe = ddl.replace(source, f"CREATE TEMP TABLE {_PROBE}", 1)
    conn.exec_driver_sql(probe.strip() + " ON COMMIT DROP")
    actual = _physical_signature(conn, schema=_SCHEMA, name=_TABLE)
    expected = _physical_signature(conn, schema="pg_temp", name=_PROBE)
    checks = sa.inspect(conn).get_check_constraints(
        _TABLE, schema=_SCHEMA
    )
    if actual != expected or {str(c["name"]) for c in checks} != {
        "ck_ton_provider_credentials_provider"
    }:
        raise RuntimeError("TON_CREDENTIAL_SCHEMA_MISMATCH")
    conn.exec_driver_sql("DROP TABLE pg_temp.efhc_ton_credential_probe")
    return not present


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", required=True)
    parser.add_argument("--expect-project", required=True)
    parser.add_argument("--expect-branch", required=True)
    parser.add_argument("--expect-database", required=True)
    args = parser.parse_args()
    expected = (
        args.expect_project, args.expect_branch, args.expect_database
    )
    raw = os.environ.get("SYNC_DATABASE_URL", "")
    if not raw or expected != _TEST_IDENTITY:
        raise RuntimeError("TON_CREDENTIAL_EXACT_TEST_TARGET_REQUIRED")
    url = make_url(raw)
    if url.drivername not in {
        "postgresql", "postgresql+psycopg", "postgresql+psycopg2",
    }:
        raise RuntimeError("TON_CREDENTIAL_SYNC_POSTGRES_REQUIRED")
    engine = sa.create_engine(url)
    try:
        with engine.begin() as conn:
            identity = conn.execute(sa.text("""
                SELECT current_setting('neon.project_id',true),
                       current_setting('neon.branch_id',true),
                       current_database()
            """)).one()
            if tuple(identity) != expected:
                raise RuntimeError(
                    "TON_CREDENTIAL_TEST_TARGET_MISMATCH"
                )
            changed = ensure_ton_credentials_schema(conn)
        print("TON credential schema: created" if changed
              else "TON credential schema: verified, no-op")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
