from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


_BONUS_SUMMARY_SQL = """
WITH bonus_events AS (
    SELECT
        CASE
            WHEN e.reason LIKE 'task_bonus:%' THEN 'tasks'
            WHEN e.reason IN ('referral_active_unit', 'referral_level_bonus')
                THEN 'referrals'
            ELSE 'manual'
        END::text AS source,
        e.id::bigint AS event_id,
        e.global_id::bigint AS global_id,
        u.username::text AS username,
        e.amount::numeric AS amount,
        COALESCE(NULLIF(e.reason, ''), 'Денежное бонусное начисление')::text AS reason,
        COALESCE(
            NULLIF(COALESCE(e.meta, '{}')::jsonb ->> 'admin_global_id', '')::bigint,
            aw.global_id
        )::bigint AS admin_global_id,
        e.created_at AS created_at
    FROM efhc_core.efhc_transfers_log AS e
    LEFT JOIN efhc_core.users AS u
      ON u.global_id = e.global_id
    LEFT JOIN efhc_admin.admin_whitelist AS aw
      ON aw.id = NULLIF(
          COALESCE(e.meta, '{}')::jsonb ->> 'admin_id',
          ''
      )::bigint
    WHERE e.system_entity IS NULL
      AND e.global_id IS NOT NULL
      AND e.direction = 'credit'
      AND e.balance_type = 'bonus'
      AND (
          e.reason LIKE 'task_bonus:%'
          OR e.reason IN ('referral_active_unit', 'referral_level_bonus')
          OR e.reason LIKE 'admin_manual_%'
          OR e.reason LIKE 'ADMIN_%'
          OR COALESCE(e.meta, '{}')::jsonb ->> 'source'
             = 'admin_manual_bank_transfer'
      )
)

SELECT
    COALESCE(SUM(amount), 0) AS total_amount,
    COALESCE(SUM(amount) FILTER (WHERE source = 'tasks'), 0) AS tasks_amount,
    COALESCE(SUM(amount) FILTER (WHERE source = 'referrals'), 0) AS referrals_amount,
    COALESCE(SUM(amount) FILTER (WHERE source = 'manual'), 0) AS manual_amount,
    COUNT(*)::bigint AS total_count,
    COUNT(*) FILTER (WHERE source = 'tasks')::bigint AS tasks_count,
    COUNT(*) FILTER (WHERE source = 'referrals')::bigint AS referrals_count,
    COUNT(*) FILTER (WHERE source = 'manual')::bigint AS manual_count
FROM bonus_events
WHERE (CAST(:global_id AS BIGINT) IS NULL OR global_id = :global_id)
  AND (CAST(:date_from AS TIMESTAMPTZ) IS NULL OR created_at >= :date_from)
  AND (CAST(:date_to AS TIMESTAMPTZ) IS NULL OR created_at <= :date_to)
"""


async def read_activity_summary(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(_BONUS_SUMMARY_SQL), params)


_BONUS_ITEMS_SQL = """
WITH bonus_events AS (
    SELECT
        CASE
            WHEN e.reason LIKE 'task_bonus:%' THEN 'tasks'
            WHEN e.reason IN ('referral_active_unit', 'referral_level_bonus')
                THEN 'referrals'
            ELSE 'manual'
        END::text AS source,
        e.id::bigint AS event_id,
        e.global_id::bigint AS global_id,
        u.username::text AS username,
        e.amount::numeric AS amount,
        COALESCE(NULLIF(e.reason, ''), 'Денежное бонусное начисление')::text AS reason,
        COALESCE(
            NULLIF(COALESCE(e.meta, '{}')::jsonb ->> 'admin_global_id', '')::bigint,
            aw.global_id
        )::bigint AS admin_global_id,
        e.created_at AS created_at
    FROM efhc_core.efhc_transfers_log AS e
    LEFT JOIN efhc_core.users AS u
      ON u.global_id = e.global_id
    LEFT JOIN efhc_admin.admin_whitelist AS aw
      ON aw.id = NULLIF(
          COALESCE(e.meta, '{}')::jsonb ->> 'admin_id',
          ''
      )::bigint
    WHERE e.system_entity IS NULL
      AND e.global_id IS NOT NULL
      AND e.direction = 'credit'
      AND e.balance_type = 'bonus'
      AND (
          e.reason LIKE 'task_bonus:%'
          OR e.reason IN ('referral_active_unit', 'referral_level_bonus')
          OR e.reason LIKE 'admin_manual_%'
          OR e.reason LIKE 'ADMIN_%'
          OR COALESCE(e.meta, '{}')::jsonb ->> 'source'
             = 'admin_manual_bank_transfer'
      )
)

SELECT
    source,
    event_id,
    global_id,
    username,
    amount,
    reason,
    admin_global_id,
    created_at
FROM bonus_events
WHERE (CAST(:global_id AS BIGINT) IS NULL OR global_id = :global_id)
  AND (CAST(:date_from AS TIMESTAMPTZ) IS NULL OR created_at >= :date_from)
  AND (CAST(:date_to AS TIMESTAMPTZ) IS NULL OR created_at <= :date_to)
  AND (:source = 'all' OR source = :source)
ORDER BY created_at DESC, event_id DESC
LIMIT :limit OFFSET :offset
"""


async def read_activity_items(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(_BONUS_ITEMS_SQL), params)
