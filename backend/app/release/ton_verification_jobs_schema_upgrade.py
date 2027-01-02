"""Guarded one-table TON verification queue addition to frozen 0001."""
from __future__ import annotations

import argparse
import os
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, make_url

_SCHEMA = "efhc_core"
_TABLE = "ton_verification_jobs"
_PROBE = "efhc_ton_verify_probe"
_LOCK = 386924107651
_TEST_IDENTITY = (
    "noisy-lake-52210282", "br-dawn-hill-bj0y46s0", "neondb"
)


def _frozen_table(*, probe: bool = False) -> sa.Table:
    # Forward-only physical contract, independent of future ORM edits.
    options: dict[str, Any] = (
        {"schema": "pg_temp", "prefixes": ["TEMPORARY"],
         "postgresql_on_commit": "DROP"} if probe else {"schema": _SCHEMA}
    )
    table = sa.Table(
        _PROBE if probe else _TABLE, sa.MetaData(),
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("reference", sa.String(128), nullable=False),
        sa.Column("required_provider", sa.String(16)),
        sa.Column("preferred_provider", sa.String(16)),
        sa.Column("priority", sa.Integer(), nullable=False,
                  server_default=sa.text("0")),
        sa.Column("state", sa.String(16), nullable=False,
                  server_default=sa.text("'pending'")),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("attempt_count", sa.BigInteger(), nullable=False,
                  server_default=sa.text("0")),
        sa.Column("leased_provider", sa.String(16)),
        sa.Column("lease_token", sa.Uuid(as_uuid=True)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("request_deadline", sa.DateTime(timezone=True)),
        sa.Column("technical_outcome", sa.String(32)),
        sa.Column("http_status", sa.Integer()),
        sa.Column("http_interval_ms", sa.Integer()),
        sa.UniqueConstraint("kind", "reference",
                            name="uq_ton_verify_kind_reference"),
        sa.CheckConstraint(
            "kind IN ('shop_submission','deposit_submission',"
            "'payout_verification','provider_recent','provider_history',"
            "'provider_reconcile','inbox_retry','http_request')",
            name="ck_ton_verify_kind"),
        sa.CheckConstraint("priority IN (0,10,20)",
                           name="ck_ton_verify_priority"),
        sa.CheckConstraint("state IN ('pending','leased','done')",
                           name="ck_ton_verify_state"),
        sa.CheckConstraint(
            "required_provider IS NULL OR required_provider IN "
            "('tonapi','toncenter')", name="ck_ton_verify_required_provider"),
        sa.CheckConstraint(
            "preferred_provider IS NULL OR (preferred_provider IN "
            "('tonapi','toncenter') AND required_provider IS NULL AND state='pending')",
            name="ck_ton_verify_preferred_provider",
        ),
        sa.CheckConstraint(
            "leased_provider IS NULL OR leased_provider IN ('tonapi','toncenter')",
            name="ck_ton_verify_leased_provider"),
        sa.CheckConstraint(
            "required_provider IS NULL OR leased_provider IS NULL "
            "OR required_provider = leased_provider",
            name="ck_ton_verify_provider_match"),
        sa.CheckConstraint(
            "(kind = 'provider_history' AND required_provider IS NOT NULL "
            "AND reference ~ '^(tonapi|toncenter):[1-9][0-9]{0,18}$' "
            "AND split_part(reference, ':', 1) = required_provider) OR "
            "(kind = 'deposit_submission' AND reference ~ "
            "'^[1-9][0-9]{0,18}:([1-9][0-9]{0,18}|[0-9a-f]{32})$') OR "
            "(kind = 'http_request' AND required_provider IS NOT NULL "
            "AND reference ~ '^[0-9a-f]{32}$') OR "
            "(kind NOT IN ('provider_history','deposit_submission','http_request') "
            "AND reference ~ '^[1-9][0-9]{0,18}$' "
            "AND (kind NOT IN ('provider_recent','provider_reconcile','inbox_retry') "
            "OR required_provider IS NULL))",
            name="ck_ton_verify_reference"),
        sa.CheckConstraint("attempt_count >= 0",
                           name="ck_ton_verify_attempt_count"),
        sa.CheckConstraint(
            "(state = 'pending' AND leased_provider IS NULL AND "
            "lease_token IS NULL AND lease_until IS NULL AND finished_at IS NULL) OR "
            "(state = 'leased' AND leased_provider IS NOT NULL AND "
            "lease_token IS NOT NULL AND lease_until IS NOT NULL AND finished_at IS NULL) OR "
            "(state = 'done' AND leased_provider IS NULL AND "
            "lease_token IS NULL AND lease_until IS NULL AND finished_at IS NOT NULL)",
            name="ck_ton_verify_lease_shape"),
        sa.CheckConstraint(
            "(kind <> 'http_request' AND request_deadline IS NULL "
            "AND technical_outcome IS NULL AND http_status IS NULL "
            "AND http_interval_ms IS NULL) OR "
            "(kind = 'http_request' AND required_provider IS NOT NULL "
            "AND preferred_provider IS NULL AND priority = 0 "
            "AND request_deadline IS NOT NULL AND ("
            "(state = 'pending' AND technical_outcome IS NULL "
            "AND http_status IS NULL AND http_interval_ms IS NULL) OR "
            "(state = 'leased' AND technical_outcome IS NOT NULL "
            "AND technical_outcome = 'admitted' "
            "AND http_status IS NULL AND http_interval_ms IS NOT NULL "
            "AND http_interval_ms >= 2000) OR "
            "(state = 'done' AND technical_outcome IS NOT NULL "
            "AND ((technical_outcome IN ('cancelled','expired') "
            "AND http_status IS NULL AND http_interval_ms IS NULL) OR "
            "(technical_outcome IN ('failed','unknown_after_admission') "
            "AND http_status IS NULL AND http_interval_ms IS NOT NULL "
            "AND http_interval_ms >= 2000) OR "
            "(technical_outcome = 'completed' AND http_status IS NOT NULL "
            "AND http_status BETWEEN 100 AND 599 AND http_interval_ms IS NOT NULL "
            "AND http_interval_ms >= 2000)))))",
            name="ck_ton_verify_http_shape"),
        **options,
    )
    sa.Index("uq_ton_verify_one_provider_lease", table.c.leased_provider,
             unique=True, postgresql_where=sa.text("state = 'leased' AND kind <> 'http_request'"))
    sa.Index("ix_ton_verify_due", table.c.due_at, table.c.priority,
             table.c.created_at, table.c.id,
             postgresql_where=sa.text("state = 'pending' AND kind <> 'http_request'"))
    sa.Index("uq_ton_verify_http_active", table.c.leased_provider,
             unique=True, postgresql_where=sa.text("state = 'leased' AND kind = 'http_request'"))
    sa.Index("ix_ton_verify_http_fifo", table.c.required_provider, table.c.id,
             postgresql_where=sa.text("state = 'pending' AND kind = 'http_request'"))
    sa.Index("ix_ton_verify_finished", table.c.finished_at,
             postgresql_where=sa.text("state = 'done'"))
    return table


def _signature(conn: Connection, qualified: str) -> tuple[Any, ...]:
    args = {"qualified": qualified}
    columns = conn.execute(sa.text("""
        SELECT a.attname, format_type(a.atttypid,a.atttypmod),
               a.attnotnull, pg_get_expr(d.adbin,d.adrelid),
               a.attidentity,a.attgenerated
          FROM pg_attribute a
          LEFT JOIN pg_attrdef d
            ON d.adrelid=a.attrelid AND d.adnum=a.attnum
         WHERE a.attrelid=to_regclass(:qualified) AND a.attnum>0
           AND NOT a.attisdropped
         ORDER BY a.attnum
    """), args).all()
    # PG18+ catalogs unnamed NOT NULL constraints with generated names
    # derived from the table name. Compare their exact column/semantics,
    # not the generated name; explicit check/unique names remain strict.
    constraints = conn.execute(sa.text("""
        SELECT contype, CASE WHEN contype IN ('p','n')
                             THEN '' ELSE conname::text END,
               pg_get_constraintdef(oid),conkey,convalidated,
               COALESCE((to_jsonb(pg_constraint)->>'conenforced')::boolean,true),
               connoinherit,condeferrable,condeferred
          FROM pg_constraint WHERE conrelid=to_regclass(:qualified)
         ORDER BY 1,2,3,4
    """), args).all()
    indexes = conn.execute(sa.text("""
        SELECT CASE WHEN i.indisprimary THEN '' ELSE c.relname::text END,
               i.indisprimary,i.indisunique,i.indisvalid,i.indisready,
               i.indnkeyatts,i.indnatts,am.amname,
               ARRAY(SELECT pg_get_indexdef(i.indexrelid,k,true)
                     FROM generate_series(1,i.indnatts) AS k),
               pg_get_expr(i.indpred,i.indrelid)
          FROM pg_index i
          JOIN pg_class c ON c.oid=i.indexrelid
          JOIN pg_am am ON am.oid=c.relam
         WHERE i.indrelid=to_regclass(:qualified)
         ORDER BY 1,2
    """), args).all()
    sequence = conn.execute(sa.text("""
        SELECT seqstart,seqincrement,seqmin,seqmax,seqcache,seqcycle
        FROM pg_sequence
        WHERE seqrelid=pg_get_serial_sequence(:qualified,'id')::regclass
    """), args).all()
    return tuple(columns), tuple(constraints), tuple(indexes), tuple(sequence)


def ensure_ton_verification_jobs_schema(conn: Connection) -> bool:
    if conn.dialect.name != "postgresql" or not conn.in_transaction():
        raise RuntimeError("TON_VERIFY_POSTGRES_TRANSACTION_REQUIRED")
    versions = conn.execute(sa.text(
        "SELECT version_num FROM efhc_core.alembic_version"
    )).scalars().all()
    if versions != ["0001"]:
        raise RuntimeError("TON_VERIFY_0001_STAMP_REQUIRED")
    conn.execute(sa.text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK})
    present = sa.inspect(conn).has_table(_TABLE, schema=_SCHEMA)
    if not present:
        _frozen_table().create(conn, checkfirst=False)
    _frozen_table(probe=True).create(conn, checkfirst=False)
    actual = _signature(conn, f"{_SCHEMA}.{_TABLE}")
    expected = _signature(conn, f"pg_temp.{_PROBE}")
    for label, observed, reference in zip(
        ("columns", "constraints", "indexes", "sequence"),
        actual, expected, strict=True,
    ):
        if observed != reference:
            raise RuntimeError(f"TON_VERIFY_SCHEMA_MISMATCH:{label}")
    conn.exec_driver_sql(f"DROP TABLE pg_temp.{_PROBE}")
    return not present


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", required=True)
    parser.add_argument("--expect-project", required=True)
    parser.add_argument("--expect-branch", required=True)
    parser.add_argument("--expect-database", required=True)
    args = parser.parse_args()
    expected = (args.expect_project, args.expect_branch, args.expect_database)
    raw = os.environ.get("SYNC_DATABASE_URL", "")
    if not raw or expected != _TEST_IDENTITY:
        raise RuntimeError("TON_VERIFY_EXACT_TEST_TARGET_REQUIRED")
    url = make_url(raw)
    if url.drivername not in {
        "postgresql", "postgresql+psycopg", "postgresql+psycopg2",
    }:
        raise RuntimeError("TON_VERIFY_SYNC_POSTGRES_REQUIRED")
    engine = sa.create_engine(url)
    try:
        with engine.begin() as conn:
            identity = conn.execute(sa.text("""
                SELECT current_setting('neon.project_id',true),
                       current_setting('neon.branch_id',true),
                       current_database()
            """)).one()
            if tuple(identity) != expected:
                raise RuntimeError("TON_VERIFY_TEST_TARGET_MISMATCH")
            changed = ensure_ton_verification_jobs_schema(conn)
        print("TON verification queue schema: created" if changed
              else "TON verification queue schema: verified, no-op")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
