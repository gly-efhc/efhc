from __future__ import annotations

from datetime import datetime
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_HISTORY_DELETE_SQL: Final[dict[str, str]] = {
    "efhc_transfers_log": """
        DELETE FROM efhc_core.efhc_transfers_log
         WHERE id IN (
            SELECT id
              FROM efhc_core.efhc_transfers_log
             WHERE created_at <= :delete_before
             ORDER BY created_at ASC, id ASC
             LIMIT :limit
             FOR UPDATE SKIP LOCKED
         )
        RETURNING id
    """,
    "payment_intents": """
        DELETE FROM efhc_core.payment_intents
         WHERE id IN (
            SELECT id
              FROM efhc_core.payment_intents
             WHERE created_at <= :delete_before
             ORDER BY created_at ASC, id ASC
             LIMIT :limit
             FOR UPDATE SKIP LOCKED
         )
        RETURNING id
    """,
    "shop_orders": """
        DELETE FROM efhc_core.shop_orders
         WHERE id IN (
            SELECT id
              FROM efhc_core.shop_orders
             WHERE created_at <= :delete_before
             ORDER BY created_at ASC, id ASC
             LIMIT :limit
             FOR UPDATE SKIP LOCKED
         )
        RETURNING id
    """,
    "withdraw_outcome_events": """
        DELETE FROM efhc_core.withdraw_outcome_events
         WHERE id IN (
            SELECT id
              FROM efhc_core.withdraw_outcome_events
             WHERE created_at <= :delete_before
             ORDER BY created_at ASC, id ASC
             LIMIT :limit
             FOR UPDATE SKIP LOCKED
         )
        RETURNING id
    """,
    "ton_inbox_logs": """
        DELETE FROM efhc_core.ton_inbox_logs
         WHERE id IN (
            SELECT id
              FROM efhc_core.ton_inbox_logs
             WHERE created_at <= :delete_before
             ORDER BY created_at ASC, id ASC
             LIMIT :limit
             FOR UPDATE SKIP LOCKED
         )
        RETURNING id
    """,
}

TX_HASH_DELETE_SQL = """
            DELETE FROM efhc_core.tx_hash_locks
             WHERE id IN (
                SELECT id
                  FROM efhc_core.tx_hash_locks
                 WHERE trusted_operation_at <= :cutoff
                 ORDER BY trusted_operation_at ASC, id ASC
                 LIMIT :limit
                 FOR UPDATE SKIP LOCKED
             )
            RETURNING id
        """

IDEMPOTENCY_DELETE_SQL = """
            DELETE FROM efhc_admin.idempotency_key
             WHERE id IN (
                SELECT id
                  FROM efhc_admin.idempotency_key
                 WHERE (
                       expires_at IS NOT NULL
                       AND expires_at <= :expires_before
                   ) OR (
                       scope = 'withdraw_approve'
                       AND created_at <= :cutoff
                   )
                 ORDER BY COALESCE(expires_at, created_at) ASC, id ASC
                 LIMIT :limit
                 FOR UPDATE SKIP LOCKED
             )
            RETURNING id
        """


async def read_oldest_financial_history(db: AsyncSession):
    return await db.execute(
        text(
            
                '\n        SELECT MIN(oldest_at)\n        FROM (\n     '
                '       SELECT MIN(created_at) AS oldest_at\n          '
                '    FROM efhc_core.efhc_transfers_log\n            '
                'UNION ALL\n            SELECT MIN(created_at) FROM '
                'efhc_core.payment_intents\n            UNION ALL\n    '
                '        SELECT MIN(created_at) FROM '
                'efhc_core.shop_orders\n            UNION ALL\n        '
                '    SELECT MIN(created_at) FROM '
                'efhc_core.withdraw_requests\n            UNION ALL\n  '
                '          SELECT MIN(created_at) FROM '
                'efhc_core.withdraw_outcome_events\n            UNION '
                'ALL\n            SELECT MIN(created_at) FROM '
                'efhc_core.ton_inbox_logs\n        ) AS '
                'retention_oldest\n        '
            
        )
    )


async def read_stale_pending_withdrawals(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                SELECT id, global_id
                  FROM efhc_core.withdraw_requests
                 WHERE status = 'PENDING'
                   AND created_at <= :cutoff
                 ORDER BY created_at ASC, id ASC
                 LIMIT :limit
                """
        ),
        params,
    )


async def read_withdraw_status(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                            SELECT status
                              FROM efhc_core.withdraw_requests
                             WHERE id = :request_id
                            """
        ),
        params,
    )


async def read_unresolved_old_hold(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                SELECT id
                  FROM efhc_core.withdraw_requests
                 WHERE created_at <= :delete_before
                   AND hold_done IS TRUE
                   AND refund_done IS FALSE
                   AND status <> 'PAID'
                 ORDER BY created_at ASC, id ASC
                 LIMIT 1
                """
        ),
        params,
    )


async def delete_history_batch(
    db: AsyncSession, table: str, delete_before: datetime, limit: int
):
    if table == "withdraw_requests":
        statement = text(
            
                '\n            DELETE FROM efhc_core.withdraw_requests '
                'AS parent\n             WHERE parent.id IN (\n        '
                '        SELECT candidate.id\n                  FROM '
                'efhc_core.withdraw_requests AS candidate\n            '
                '     WHERE candidate.created_at <= :delete_before\n   '
                '                AND NOT EXISTS (\n                    '
                '    SELECT 1\n                          FROM '
                'efhc_core.withdraw_outcome_events AS child\n          '
                '               WHERE child.withdraw_request_id = '
                'candidate.id\n                           AND '
                'child.created_at > :delete_before\n                   '
                ')\n                 ORDER BY candidate.created_at '
                'ASC, candidate.id ASC\n                 LIMIT :limit\n'
                '                 FOR UPDATE OF candidate SKIP LOCKED\n'
                '             )\n            RETURNING parent.id\n     '
                '       '
            
        )
    else:
        sql = _HISTORY_DELETE_SQL.get(table)
        if sql is None:
            raise ValueError("RETENTION_TABLE_NOT_ALLOWED")
        statement = text(sql)
    return await db.execute(
        statement, {"delete_before": delete_before, "limit": int(limit)}
    )


async def delete_replay_batch(
    db: AsyncSession, statement: str, params: dict[str, object]
):
    if statement not in (TX_HASH_DELETE_SQL, IDEMPOTENCY_DELETE_SQL):
        raise ValueError("RETENTION_TABLE_NOT_ALLOWED")
    return await db.execute(text(statement), params)


async def try_retention_advisory_lock(
    db: AsyncSession, lock_key: int
) -> bool:
    (
        'Acquire the existing bigint advisory key until caller '
        'transaction ends.'
    )
    result = await db.execute(
        text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
        {"lock_key": lock_key},
    )
    return bool(result.scalar_one())
