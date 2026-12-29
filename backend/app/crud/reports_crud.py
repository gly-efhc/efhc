from __future__ import annotations

from typing import Any

from app.models.panels_models import Panel, panel_is_operational_clause
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession


async def count_users(db: AsyncSession):
    return await db.execute(
        text("SELECT COUNT(1) FROM efhc_core.users")
    )


async def count_operational_panels(db: AsyncSession):
    return await db.execute(
        select(func.count(Panel.id)).where(
            Panel.is_active.is_(True),
            panel_is_operational_clause(),
        )
    )


async def sum_generated_energy(db: AsyncSession):
    return await db.execute(
        text(
            "SELECT COALESCE(SUM(total_generated_kwh),0) "
            "FROM efhc_core.users"
        )
    )


async def read_bank_flows(db: AsyncSession):
    return await db.execute(
        text(
            """
            SELECT
                  COALESCE(SUM(CASE WHEN direction='credit'
                    THEN amount ELSE 0 END), 0) AS bank_outflow,
                  COALESCE(SUM(CASE WHEN direction='debit'
                    THEN amount ELSE 0 END), 0) AS bank_inflow
                FROM efhc_core.efhc_transfers_log
                """
        )
    )


async def count_pending_withdrawals(db: AsyncSession):
    return await db.execute(
        text(
            "SELECT COUNT(1) FROM efhc_core.withdraw_requests "
            "WHERE status='PENDING'"
        )
    )


async def count_approved_withdrawals(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT COUNT(1)
                FROM efhc_core.withdraw_requests
                WHERE status='APPROVED' AND updated_at >= :from_ts
                """
        ),
        params,
    )


async def count_deficit_operations(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT COUNT(1)
                FROM efhc_core.efhc_transfers_log
                WHERE created_at >= :from_ts
                  AND (
                    CAST(meta AS jsonb)->>'bank_deficit_mode'
                  ) = 'true'
                """
        ),
        params,
    )


async def count_idempotency_conflicts(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT COUNT(1)
                FROM efhc_core.efhc_transfers_log
                WHERE created_at >= :from_ts
                  AND (
                    CAST(meta AS jsonb)->>'idk_conflict'
                  ) = 'true'
                """
        ),
        params,
    )


async def count_ton_events(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            SELECT COUNT(1)
                FROM efhc_core.ton_inbox_logs
                WHERE created_at >= :from_ts
                """
        ),
        params,
    )


async def daily_new_users(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            SELECT DATE(created_at) AS d, COUNT(1)
                FROM efhc_core.users
                WHERE created_at >= :from_ts
                GROUP BY DATE(created_at)
                """
        ),
        params,
    )


async def daily_bank_flows(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            SELECT
                  DATE(created_at) AS d,
                  COALESCE(SUM(CASE WHEN direction='credit'
                    THEN amount ELSE 0 END), 0) AS bank_outflow,
                  COALESCE(SUM(CASE WHEN direction='debit'
                    THEN amount ELSE 0 END), 0) AS bank_inflow
                FROM efhc_core.efhc_transfers_log
                WHERE created_at >= :from_ts
                GROUP BY DATE(created_at)
                """
        ),
        params,
    )


async def daily_approved_withdrawals(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT DATE(updated_at) AS d, COUNT(1)
                FROM efhc_core.withdraw_requests
                WHERE status='APPROVED' AND updated_at >= :from_ts
                GROUP BY DATE(updated_at)
                """
        ),
        params,
    )


async def daily_ton_events(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            SELECT DATE(created_at) AS d, COUNT(1)
                FROM efhc_core.ton_inbox_logs
                WHERE created_at >= :from_ts
                GROUP BY DATE(created_at)
                """
        ),
        params,
    )


async def read_efhc_logs(
    db: AsyncSession, cond: str, params: dict[str, Any]
):
    if cond == "TRUE":
        sql = (
            "SELECT\n"
            "  id, tg_id, amount, direction, "
            "balance_type,\n"
            "  reason, idempotency_key, meta, "
            "created_at\n"
            "FROM efhc_core.efhc_transfers_log\n"
            "WHERE TRUE\n"
            "ORDER BY created_at ASC, id ASC\n"
            "LIMIT :lim\n"
        )
    else:
        sql = (
            "SELECT\n"
            "  id, tg_id, amount, direction, "
            "balance_type,\n"
            "  reason, idempotency_key, meta, "
            "created_at\n"
            "FROM efhc_core.efhc_transfers_log\n"
            "WHERE (created_at, id) > (:ca, :cid)\n"
            "ORDER BY created_at ASC, id ASC\n"
            "LIMIT :lim\n"
        )
    return await db.execute(text(sql), params)


async def read_ton_logs(
    db: AsyncSession, cond: str, params: dict[str, Any]
):
    # Conditions are constructed exclusively from known bound-parameter
    # keys.
    clauses = ["TRUE"]
    if "st" in params:
        clauses.append("status = :st")
    if "ca" in params and "cid" in params:
        clauses.append("(created_at, id) > (:ca, :cid)")
    sql = (
        (
            'SELECT id, tx_hash, from_address, to_address, amount, '
            'memo, status, retries_count, next_retry_at, last_error, '
            'created_at FROM efhc_core.ton_inbox_logs WHERE '
        ) + " AND ".join(clauses) + " "
        "ORDER BY created_at ASC, id ASC LIMIT :lim"
    )
    return await db.execute(text(sql), params)


async def read_lag_diagnostics(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
        SELECT
          EXTRACT(EPOCH FROM (processed_at - created_at)) AS lag_sec
        FROM efhc_core.ton_inbox_logs
        WHERE created_at >= :from_ts
          AND processed_at IS NOT NULL
          AND status LIKE 'credited%%'
    """),
        params,
    )


async def read_top_bank_users(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text("""
        SELECT
          tg_id,
                  COALESCE(SUM(CASE WHEN direction='credit'
                    THEN amount ELSE 0 END), 0) AS bank_outflow,
                  COALESCE(SUM(CASE WHEN direction='debit'
                    THEN amount ELSE 0 END), 0) AS bank_inflow,
          COUNT(1) AS cnt,
          COALESCE(SUM(ABS(amount)),0) AS turnover
        FROM efhc_core.efhc_transfers_log
        WHERE created_at >= :from_ts
          AND tg_id IS NOT NULL
        GROUP BY tg_id
        ORDER BY turnover DESC
        LIMIT :lim
    """),
        params,
    )


async def read_shop_sales(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text("""
        SELECT
          expected_currency,
          status,
          COUNT(1) AS orders_count,
          COALESCE(SUM(expected_amount),0) AS total_amount
        FROM efhc_core.shop_orders
        WHERE created_at >= :from_ts
        GROUP BY expected_currency, status
        ORDER BY expected_currency NULLS LAST, status NULLS LAST
    """),
        params,
    )
