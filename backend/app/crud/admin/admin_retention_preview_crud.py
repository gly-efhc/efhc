"""Only aggregate observations of the six approved history relations."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Fixed SQL allowlist; service verifies it against the canon.
TABLE_NAMES = (
    "efhc_transfers_log",
    "payment_intents",
    "shop_orders",
    "withdraw_requests",
    "withdraw_outcome_events",
    "ton_inbox_logs",
)
AGE_COUNT_LIMIT = 100_000

_SIZE_SQL = text("""
    SELECT c.relname AS name,
           pg_relation_size(c.oid) AS heap_bytes,
           pg_table_size(c.oid) AS table_bytes,
           pg_indexes_size(c.oid) AS indexes_bytes,
           CASE WHEN c.reltoastrelid = 0 THEN 0
                ELSE pg_total_relation_size(c.reltoastrelid)
           END AS toast_bytes,
           pg_total_relation_size(c.oid) AS total_bytes
      FROM pg_catalog.pg_class c
      JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'efhc_core'
       AND c.relkind IN ('r', 'p')
       AND c.relname = ANY(CAST(:tables AS text[]))
""")

# Table identifiers originate only from the six fixed names above.
# Limit each indexable created_at scan, not the entire relation.
_AGE_SQL = text(" UNION ALL ".join(
    f"SELECT '{name}' AS name, count(*) AS age_count "
    f"FROM (SELECT 1 FROM efhc_core.{name} "
    "WHERE created_at <= :cutoff LIMIT :cap) AS bounded_age"
    for name in TABLE_NAMES
))


async def _bounded_rows(
    db: AsyncSession,
    statement: Any,
    params: dict[str, Any],
) -> list[dict[str, Any]]:
    # Restore transaction-local timeout settings on success *and*
    # failure; leave the caller's transaction usable after timeout.
    async with db.begin_nested() as observation:
        await db.execute(text("SET LOCAL statement_timeout = '1500ms'"))
        await db.execute(text("SET LOCAL lock_timeout = '250ms'"))
        result = await db.execute(statement, params)
        rows = [dict(row) for row in result.mappings().all()]
        await observation.rollback()
    return rows


async def read_relation_sizes(
    db: AsyncSession,
) -> list[dict[str, Any]]:
    return await _bounded_rows(
        db, _SIZE_SQL, {"tables": list(TABLE_NAMES)}
    )


async def read_age_counts(
    db: AsyncSession, *, cutoff: datetime
) -> list[dict[str, Any]]:
    return await _bounded_rows(
        db, _AGE_SQL,
        {"cutoff": cutoff, "cap": AGE_COUNT_LIMIT + 1},
    )
