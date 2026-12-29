from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def read_runtime(db: AsyncSession):
    q_logs = text(
        
            '\n        WITH journal AS (\n          SELECT *, CASE '
            "WHEN status = 'credited' AND resolved_global_id IS NOT "
            "NULL\n             AND meta ->> 'deposit_purpose' = "
            "'direct_efhc_jetton_deposit'\n             AND meta ->> "
            "'credited_efhc' ~ '^[0-9]+([.][0-9]{1,8})?$'\n            "
            " THEN (meta ->> 'credited_efhc')::numeric END AS "
            'verified_efhc\n          FROM efhc_core.ton_inbox_logs\n  '
            '      )\n        SELECT\n          COUNT(*) FILTER (WHERE '
            'verified_efhc > 0) AS credited_efhc_operations_count,\n   '
            '       COALESCE(SUM(verified_efhc) FILTER (WHERE '
            'verified_efhc > 0), 0) AS credited_efhc_total,\n          '
            'COALESCE(SUM(verified_efhc) FILTER (WHERE verified_efhc > '
            "0 AND processed_at >= NOW() - INTERVAL '30 days'), 0) AS "
            'credited_efhc_30d,\n          COALESCE(SUM(verified_efhc) '
            'FILTER (WHERE verified_efhc > 0 AND processed_at >= NOW() '
            "- INTERVAL '24 hours'), 0) AS credited_efhc_24h,\n        "
            '  COALESCE(COUNT(*), 0) AS total_count,\n          '
            "COALESCE(SUM(CASE WHEN status = 'pending_manual'\n        "
            '    THEN 1 ELSE 0 END), 0) AS pending_manual_count,\n     '
            "     COALESCE(SUM(CASE WHEN status = 'error_retry'\n      "
            '      THEN 1 ELSE 0 END), 0) AS error_retry_count,\n      '
            '    COALESCE(SUM(CASE WHEN status = '
            "'error_user_not_found'\n            THEN 1 ELSE 0 END), "
            '0) AS error_user_count,\n          COALESCE(SUM(CASE WHEN '
            "status = 'credited'\n            THEN 1 ELSE 0 END), 0) "
            'AS auto_credited_count,\n          COALESCE(SUM(CASE WHEN '
            "status LIKE 'error_%'\n            THEN 1 ELSE 0 END), 0) "
            'AS error_total,\n          COALESCE(SUM(CASE WHEN status '
            "NOT IN (\n              'credited', 'paid_auto', "
            "'paid_pending_manual', 'pending_manual'\n            ) "
            'AND (next_retry_at IS NULL OR next_retry_at <= NOW())\n   '
            '         THEN 1 ELSE 0 END), 0) AS retry_waiting_count\n  '
            '      FROM journal\n        '
        
    )
    q_statuses = text(
        """
        SELECT status, COUNT(*) AS cnt
        FROM efhc_core.ton_inbox_logs
        GROUP BY status
        ORDER BY status
        """
    )
    q_intents = text(
        """
        SELECT COALESCE(COUNT(*), 0) AS pending_intents_count
        FROM efhc_core.payment_intents
        WHERE purpose = 'deposit_efhc'
          AND status = 'PENDING'
        """
    )
    q_unmatched = text(
        "SELECT COALESCE(COUNT(*), 0) AS cnt "
        "FROM efhc_core.unmatched_incoming"
    )
    q_reconcile = text(
        "SELECT value FROM efhc_core.app_settings "
        "WHERE key = 'scheduler.ton_reconcile_last_success_at' LIMIT 1"
    )
    q_watcher = text(
        "SELECT status, executed_at FROM efhc_core.scheduler_task_log "
        "WHERE task_name = 'check_ton_inbox' "
        "ORDER BY executed_at DESC LIMIT 1"
    )

    log_row: Mapping[str, Any] = dict(
        (await db.execute(q_logs)).mappings().first() or {}
    )
    intent_row: Mapping[str, Any] = dict(
        (await db.execute(q_intents)).mappings().first() or {}
    )
    status_rows = (await db.execute(q_statuses)).mappings().all()
    unmatched_count = int(
        (await db.execute(q_unmatched)).scalar_one_or_none() or 0
    )
    reconcile_value = (
        await db.execute(q_reconcile)
    ).scalar_one_or_none()
    watcher_row = (await db.execute(q_watcher)).mappings().first()

    return (
        log_row,
        intent_row,
        status_rows,
        unmatched_count,
        reconcile_value,
        watcher_row,
    )


async def read_inbox(
    db: AsyncSession,
    *,
    status: str | None,
    q: str | None,
    gid: int | None,
    cursor_id: int | None,
    safe_limit: int,
):
    rows = (
        (
            await db.execute(
                text(
                    (
                        '\n            SELECT id, tx_hash, amount, '
                        'memo, from_address, to_address,\n             '
                        "      meta ->> 'financial_asset' AS asset,\n  "
                        "                 meta ->> 'deposit_purpose' "
                        'AS purpose,\n                   CASE WHEN '
                        "status = 'credited' AND resolved_global_id IS "
                        'NOT NULL\n                          AND meta '
                        "->> 'deposit_purpose' = "
                        "'direct_efhc_jetton_deposit'\n                "
                        "        THEN meta ->> 'credited_efhc' END AS "
                        'credited_efhc,\n                   status, '
                        'resolved_global_id, parsed_tg_id, '
                        'parsed_sku,\n                   '
                        'retries_count, next_retry_at, processed_at, '
                        'last_error,\n                   created_at, '
                        'updated_at\n              FROM '
                        'efhc_core.ton_inbox_logs\n             WHERE '
                        '(CAST(:status AS TEXT) IS NULL OR status = '
                        ':status)\n               AND (CAST(:gid AS '
                        'BIGINT) IS NULL OR resolved_global_id = '
                        ':gid)\n               AND (CAST(:cursor_id AS '
                        'BIGINT) IS NULL OR id < :cursor_id)\n         '
                        '      AND (\n                 CAST(:q AS '
                        "TEXT) IS NULL OR tx_hash ILIKE ('%' || :q || "
                        "'%')\n                 OR COALESCE(memo, '') "
                        "ILIKE ('%' || :q || '%')\n                 OR "
                        "COALESCE(from_address, '') ILIKE ('%' || :q "
                        "|| '%')\n                 OR "
                        "COALESCE(to_address, '') ILIKE ('%' || :q || "
                        "'%')\n               )\n             ORDER BY "
                        'id DESC\n             LIMIT :lim\n            '
                    )
                ),
                {
                    "status": status.strip()
                    if status and status.strip()
                    else None,
                    "gid": gid,
                    "cursor_id": cursor_id,
                    "q": q.strip() if q and q.strip() else None,
                    "lim": safe_limit + 1,
                },
            )
        )
        .mappings()
        .all()
    )
    return rows


async def read_unmatched(
    db: AsyncSession,
    *,
    q: str | None,
    gid: int | None,
    cursor_id: int | None,
    safe_limit: int,
):
    rows = (
        (
            await db.execute(
                text(
                    (
                        '\n            SELECT id, tx_hash, asset, '
                        'amount_asset_d8, from_address,\n              '
                        '     to_address, memo, reason, '
                        'resolved_global_id, created_at\n              '
                        'FROM efhc_core.unmatched_incoming\n           '
                        '  WHERE (CAST(:gid AS BIGINT) IS NULL OR '
                        'resolved_global_id = :gid)\n               '
                        'AND (CAST(:cursor_id AS BIGINT) IS NULL OR id '
                        '< :cursor_id)\n               AND (\n         '
                        '        CAST(:q AS TEXT) IS NULL OR tx_hash '
                        "ILIKE ('%' || :q || '%')\n                 OR "
                        "COALESCE(memo, '') ILIKE ('%' || :q || '%')\n "
                        "                OR COALESCE(reason, '') ILIKE "
                        "('%' || :q || '%')\n               )\n        "
                        '     ORDER BY id DESC\n             LIMIT '
                        ':lim\n            '
                    )
                ),
                {
                    "gid": gid,
                    "cursor_id": cursor_id,
                    "q": q.strip() if q and q.strip() else None,
                    "lim": safe_limit + 1,
                },
            )
        )
        .mappings()
        .all()
    )
    return rows
