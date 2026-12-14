from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def read_runtime(db: AsyncSession):
    q_logs = text(
        """
        WITH journal AS (
          SELECT *, CASE WHEN status = 'credited' AND resolved_global_id IS NOT NULL
             AND meta ->> 'deposit_purpose' = 'direct_efhc_jetton_deposit'
             AND meta ->> 'credited_efhc' ~ '^[0-9]+([.][0-9]{1,8})?$'
             THEN (meta ->> 'credited_efhc')::numeric END AS verified_efhc
          FROM efhc_core.ton_inbox_logs
        )
        SELECT
          COUNT(*) FILTER (WHERE verified_efhc > 0) AS credited_efhc_operations_count,
          COALESCE(SUM(verified_efhc) FILTER (WHERE verified_efhc > 0), 0) AS credited_efhc_total,
          COALESCE(SUM(verified_efhc) FILTER (WHERE verified_efhc > 0 AND processed_at >= NOW() - INTERVAL '30 days'), 0) AS credited_efhc_30d,
          COALESCE(SUM(verified_efhc) FILTER (WHERE verified_efhc > 0 AND processed_at >= NOW() - INTERVAL '24 hours'), 0) AS credited_efhc_24h,
          COALESCE(COUNT(*), 0) AS total_count,
          COALESCE(SUM(CASE WHEN status = 'pending_manual'
            THEN 1 ELSE 0 END), 0) AS pending_manual_count,
          COALESCE(SUM(CASE WHEN status = 'error_retry'
            THEN 1 ELSE 0 END), 0) AS error_retry_count,
          COALESCE(SUM(CASE WHEN status = 'error_user_not_found'
            THEN 1 ELSE 0 END), 0) AS error_user_count,
          COALESCE(SUM(CASE WHEN status = 'credited'
            THEN 1 ELSE 0 END), 0) AS auto_credited_count,
          COALESCE(SUM(CASE WHEN status LIKE 'error_%'
            THEN 1 ELSE 0 END), 0) AS error_total,
          COALESCE(SUM(CASE WHEN status NOT IN (
              'credited', 'paid_auto', 'paid_pending_manual', 'pending_manual'
            ) AND (next_retry_at IS NULL OR next_retry_at <= NOW())
            THEN 1 ELSE 0 END), 0) AS retry_waiting_count
        FROM journal
        """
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
    reconcile_value = (await db.execute(q_reconcile)).scalar_one_or_none()
    watcher_row = (await db.execute(q_watcher)).mappings().first()

    return log_row, intent_row, status_rows, unmatched_count, reconcile_value, watcher_row


async def read_inbox(db: AsyncSession, *, status: str | None, q: str | None, gid: int | None, cursor_id: int | None, safe_limit: int):
    rows = (await db.execute(
        text(
            """
            SELECT id, tx_hash, amount, memo, from_address, to_address,
                   meta ->> 'financial_asset' AS asset,
                   meta ->> 'deposit_purpose' AS purpose,
                   CASE WHEN status = 'credited' AND resolved_global_id IS NOT NULL
                          AND meta ->> 'deposit_purpose' = 'direct_efhc_jetton_deposit'
                        THEN meta ->> 'credited_efhc' END AS credited_efhc,
                   status, resolved_global_id, parsed_tg_id, parsed_sku,
                   retries_count, next_retry_at, processed_at, last_error,
                   created_at, updated_at
              FROM efhc_core.ton_inbox_logs
             WHERE (CAST(:status AS TEXT) IS NULL OR status = :status)
               AND (CAST(:gid AS BIGINT) IS NULL OR resolved_global_id = :gid)
               AND (CAST(:cursor_id AS BIGINT) IS NULL OR id < :cursor_id)
               AND (
                 CAST(:q AS TEXT) IS NULL OR tx_hash ILIKE ('%' || :q || '%')
                 OR COALESCE(memo, '') ILIKE ('%' || :q || '%')
                 OR COALESCE(from_address, '') ILIKE ('%' || :q || '%')
                 OR COALESCE(to_address, '') ILIKE ('%' || :q || '%')
               )
             ORDER BY id DESC
             LIMIT :lim
            """
        ),
        {
            "status": status.strip() if status and status.strip() else None,
            "gid": gid,
            "cursor_id": cursor_id,
            "q": q.strip() if q and q.strip() else None,
            "lim": safe_limit + 1,
        },
    )).mappings().all()
    return rows


async def read_unmatched(db: AsyncSession, *, q: str | None, gid: int | None, cursor_id: int | None, safe_limit: int):
    rows = (await db.execute(
        text(
            """
            SELECT id, tx_hash, asset, amount_asset_d8, from_address,
                   to_address, memo, reason, resolved_global_id, created_at
              FROM efhc_core.unmatched_incoming
             WHERE (CAST(:gid AS BIGINT) IS NULL OR resolved_global_id = :gid)
               AND (CAST(:cursor_id AS BIGINT) IS NULL OR id < :cursor_id)
               AND (
                 CAST(:q AS TEXT) IS NULL OR tx_hash ILIKE ('%' || :q || '%')
                 OR COALESCE(memo, '') ILIKE ('%' || :q || '%')
                 OR COALESCE(reason, '') ILIKE ('%' || :q || '%')
               )
             ORDER BY id DESC
             LIMIT :lim
            """
        ),
        {
            "gid": gid,
            "cursor_id": cursor_id,
            "q": q.strip() if q and q.strip() else None,
            "lim": safe_limit + 1,
        },
    )).mappings().all()
    return rows

             THEN (meta ->> 'credited_efhc')::numeric END AS verified_efhc
          FROM efhc_core.ton_inbox_logs
        )
        SELECT
          COUNT(*) FILTER (WHERE verified_efhc > 0) AS credited_efhc_operations_count,
          COALESCE(SUM(verified_efhc) FILTER (WHERE verified_efhc > 0), 0) AS credited_efhc_total,
          COALESCE(SUM(verified_efhc) FILTER (WHERE verified_efhc > 0 AND processed_at >= NOW() - INTERVAL '30 days'), 0) AS credited_efhc_30d,
          COALESCE(SUM(verified_efhc) FILTER (WHERE verified_efhc > 0 AND processed_at >= NOW() - INTERVAL '24 hours'), 0) AS credited_efhc_24h,
          COALESCE(COUNT(*), 0) AS total_count,
          COALESCE(SUM(CASE WHEN status = 'pending_manual'
            THEN 1 ELSE 0 END), 0) AS pending_manual_count,
          COALESCE(SUM(CASE WHEN status = 'error_retry'
            THEN 1 ELSE 0 END), 0) AS error_retry_count,
          COALESCE(SUM(CASE WHEN status = 'error_user_not_found'
            THEN 1 ELSE 0 END), 0) AS error_user_count,
          COALESCE(SUM(CASE WHEN status = 'credited'
            THEN 1 ELSE 0 END), 0) AS auto_credited_count,
          COALESCE(SUM(CASE WHEN status LIKE 'error_%'
            THEN 1 ELSE 0 END), 0) AS error_total,
          COALESCE(SUM(CASE WHEN status NOT IN (
              'credited', 'paid_auto', 'paid_pending_manual', 'pending_manual'
            ) AND (next_retry_at IS NULL OR next_retry_at <= NOW())
            THEN 1 ELSE 0 END), 0) AS retry_waiting_count
        FROM efhc_core.ton_inbox_logs
        """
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
    reconcile_value = (await db.execute(q_reconcile)).scalar_one_or_none()
    watcher_row = (await db.execute(q_watcher)).mappings().first()

    return log_row, intent_row, status_rows, unmatched_count, reconcile_value, watcher_row


async def read_inbox(db: AsyncSession, *, status: str | None, q: str | None, gid: int | None, cursor_id: int | None, safe_limit: int):
    rows = (await db.execute(
        text(
            """
            SELECT id, tx_hash, amount, memo, from_address, to_address,
                   meta ->> 'financial_asset' AS asset,
                   meta ->> 'deposit_purpose' AS purpose,
                   CASE WHEN status = 'credited' AND resolved_global_id IS NOT NULL
                          AND meta ->> 'deposit_purpose' = 'direct_efhc_jetton_deposit'
                        THEN meta ->> 'credited_efhc' END AS credited_efhc,
                   status, resolved_global_id, parsed_tg_id, parsed_sku,
                   retries_count, next_retry_at, processed_at, last_error,
                   created_at, updated_at
              FROM efhc_core.ton_inbox_logs
             WHERE (CAST(:status AS TEXT) IS NULL OR status = :status)
               AND (CAST(:gid AS BIGINT) IS NULL OR resolved_global_id = :gid)
               AND (CAST(:cursor_id AS BIGINT) IS NULL OR id < :cursor_id)
               AND (
                 CAST(:q AS TEXT) IS NULL OR tx_hash ILIKE ('%' || :q || '%')
                 OR COALESCE(memo, '') ILIKE ('%' || :q || '%')
                 OR COALESCE(from_address, '') ILIKE ('%' || :q || '%')
                 OR COALESCE(to_address, '') ILIKE ('%' || :q || '%')
               )
             ORDER BY id DESC
             LIMIT :lim
            """
        ),
        {
            "status": status.strip() if status and status.strip() else None,
            "gid": gid,
            "cursor_id": cursor_id,
            "q": q.strip() if q and q.strip() else None,
            "lim": safe_limit + 1,
        },
    )).mappings().all()
    return rows


async def read_unmatched(db: AsyncSession, *, q: str | None, gid: int | None, cursor_id: int | None, safe_limit: int):
    rows = (await db.execute(
        text(
            """
            SELECT id, tx_hash, asset, amount_asset_d8, from_address,
                   to_address, memo, reason, resolved_global_id, created_at
              FROM efhc_core.unmatched_incoming
             WHERE (CAST(:gid AS BIGINT) IS NULL OR resolved_global_id = :gid)
               AND (CAST(:cursor_id AS BIGINT) IS NULL OR id < :cursor_id)
               AND (
                 CAST(:q AS TEXT) IS NULL OR tx_hash ILIKE ('%' || :q || '%')
                 OR COALESCE(memo, '') ILIKE ('%' || :q || '%')
                 OR COALESCE(reason, '') ILIKE ('%' || :q || '%')
               )
             ORDER BY id DESC
             LIMIT :lim
            """
        ),
        {
            "gid": gid,
            "cursor_id": cursor_id,
            "q": q.strip() if q and q.strip() else None,
            "lim": safe_limit + 1,
        },
    )).mappings().all()
    return rows
