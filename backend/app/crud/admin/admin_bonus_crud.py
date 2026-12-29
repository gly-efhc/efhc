from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_BONUS_SUMMARY_SQL = (
    '\nWITH bonus_events AS (\n    SELECT\n        CASE\n            '
    "WHEN e.reason LIKE 'task_bonus:%' THEN 'tasks'\n            WHEN "
    "e.reason IN ('referral_active_unit', 'referral_level_bonus')\n    "
    "            THEN 'referrals'\n            ELSE 'manual'\n        "
    'END::text AS source,\n        e.id::bigint AS event_id,\n        '
    'e.global_id::bigint AS global_id,\n        u.username::text AS '
    'username,\n        e.amount::numeric AS amount,\n        '
    "COALESCE(NULLIF(e.reason, ''), 'Денежное бонусное "
    "начисление')::text AS reason,\n        COALESCE(\n            "
    "NULLIF(COALESCE(e.meta, '{}')::jsonb ->> 'admin_global_id', "
    "'')::bigint,\n            aw.global_id\n        )::bigint AS "
    'admin_global_id,\n        e.created_at AS created_at,\n        '
    "COALESCE(NULLIF(COALESCE(e.meta, '{}')::jsonb ->> 'task_type', "
    "''), t.type)::text AS task_type\n    FROM "
    'efhc_core.efhc_transfers_log AS e\n    LEFT JOIN efhc_core.users '
    'AS u\n      ON u.global_id = e.global_id\n    LEFT JOIN '
    "efhc_core.tasks AS t\n      ON e.reason LIKE 'task_bonus:%' AND "
    't.code = SUBSTRING(e.reason FROM 12)\n    LEFT JOIN '
    'efhc_admin.admin_whitelist AS aw\n      ON aw.id = NULLIF(\n      '
    "    COALESCE(e.meta, '{}')::jsonb ->> 'admin_id',\n          ''\n "
    '     )::bigint\n    WHERE e.system_entity IS NULL\n      AND '
    "e.global_id IS NOT NULL\n      AND e.direction = 'credit'\n      "
    "AND e.balance_type = 'bonus'\n      AND (\n          e.reason "
    "LIKE 'task_bonus:%'\n          OR e.reason IN "
    "('referral_active_unit', 'referral_level_bonus')\n          OR "
    "e.reason LIKE 'admin_manual_%'\n          OR e.reason LIKE "
    "'ADMIN_%'\n          OR COALESCE(e.meta, '{}')::jsonb ->> "
    "'source'\n             = 'admin_manual_bank_transfer'\n      )\n"
    ')\n\nSELECT\n    COALESCE(SUM(amount), 0) AS total_amount,\n    '
    "COALESCE(SUM(amount) FILTER (WHERE source = 'tasks'), 0) AS "
    'tasks_amount,\n    COALESCE(SUM(amount) FILTER (WHERE source = '
    "'referrals'), 0) AS referrals_amount,\n    COALESCE(SUM(amount) "
    "FILTER (WHERE source = 'manual'), 0) AS manual_amount,\n    "
    'COUNT(*)::bigint AS total_count,\n    COUNT(*) FILTER (WHERE '
    "source = 'tasks')::bigint AS tasks_count,\n    COUNT(*) FILTER "
    "(WHERE source = 'referrals')::bigint AS referrals_count,\n    "
    "COUNT(*) FILTER (WHERE source = 'manual')::bigint AS "
    'manual_count,\n    COALESCE(SUM(amount) FILTER (WHERE source = '
    "'tasks' AND task_type = 'join_channel'), 0) AS "
    "join_channel_amount,\n    COUNT(*) FILTER (WHERE source = 'tasks' "
    "AND task_type = 'join_channel')::bigint AS join_channel_count,\n  "
    "  COALESCE(SUM(amount) FILTER (WHERE source = 'tasks' AND "
    "task_type = 'watch_ad'), 0) AS watch_ad_amount,\n    COUNT(*) "
    "FILTER (WHERE source = 'tasks' AND task_type = "
    "'watch_ad')::bigint AS watch_ad_count,\n    COALESCE(SUM(amount) "
    "FILTER (WHERE source = 'tasks' AND task_type = 'visit'), 0) AS "
    "visit_amount,\n    COUNT(*) FILTER (WHERE source = 'tasks' AND "
    "task_type = 'visit')::bigint AS visit_count,\n    "
    "COALESCE(SUM(amount) FILTER (WHERE source = 'tasks' AND task_type "
    "= 'partner_webapp'), 0) AS partner_webapp_amount,\n    COUNT(*) "
    "FILTER (WHERE source = 'tasks' AND task_type = "
    "'partner_webapp')::bigint AS partner_webapp_count,\n    "
    "COALESCE(SUM(amount) FILTER (WHERE source = 'tasks' AND task_type "
    "= 'partner_bot'), 0) AS partner_bot_amount,\n    COUNT(*) FILTER "
    "(WHERE source = 'tasks' AND task_type = 'partner_bot')::bigint AS "
    'partner_bot_count,\n    COALESCE(SUM(amount) FILTER (WHERE source '
    "= 'tasks' AND (task_type IS NULL OR task_type NOT IN "
    "('join_channel', 'watch_ad', 'visit', 'partner_webapp', "
    "'partner_bot'))), 0) AS unclassified_task_amount,\n    COUNT(*) "
    "FILTER (WHERE source = 'tasks' AND (task_type IS NULL OR "
    "task_type NOT IN ('join_channel', 'watch_ad', 'visit', "
    "'partner_webapp', 'partner_bot')))::bigint AS "
    'unclassified_task_count\nFROM bonus_events\nWHERE '
    '(CAST(:global_id AS BIGINT) IS NULL OR global_id = :global_id)\n  '
    'AND (CAST(:date_from AS TIMESTAMPTZ) IS NULL OR created_at >= '
    ':date_from)\n  AND (CAST(:date_to AS TIMESTAMPTZ) IS NULL OR '
    'created_at <= :date_to)\n'
)


async def read_activity_summary(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(text(_BONUS_SUMMARY_SQL), params)


_BONUS_ITEMS_SQL = (
    '\nWITH bonus_events AS (\n    SELECT\n        CASE\n            '
    "WHEN e.reason LIKE 'task_bonus:%' THEN 'tasks'\n            WHEN "
    "e.reason IN ('referral_active_unit', 'referral_level_bonus')\n    "
    "            THEN 'referrals'\n            ELSE 'manual'\n        "
    'END::text AS source,\n        e.id::bigint AS event_id,\n        '
    'e.global_id::bigint AS global_id,\n        u.username::text AS '
    'username,\n        e.amount::numeric AS amount,\n        '
    "COALESCE(NULLIF(e.reason, ''), 'Денежное бонусное "
    "начисление')::text AS reason,\n        COALESCE(\n            "
    "NULLIF(COALESCE(e.meta, '{}')::jsonb ->> 'admin_global_id', "
    "'')::bigint,\n            aw.global_id\n        )::bigint AS "
    'admin_global_id,\n        e.created_at AS created_at\n    FROM '
    'efhc_core.efhc_transfers_log AS e\n    LEFT JOIN efhc_core.users '
    'AS u\n      ON u.global_id = e.global_id\n    LEFT JOIN '
    'efhc_admin.admin_whitelist AS aw\n      ON aw.id = NULLIF(\n      '
    "    COALESCE(e.meta, '{}')::jsonb ->> 'admin_id',\n          ''\n "
    '     )::bigint\n    WHERE e.system_entity IS NULL\n      AND '
    "e.global_id IS NOT NULL\n      AND e.direction = 'credit'\n      "
    "AND e.balance_type = 'bonus'\n      AND (\n          e.reason "
    "LIKE 'task_bonus:%'\n          OR e.reason IN "
    "('referral_active_unit', 'referral_level_bonus')\n          OR "
    "e.reason LIKE 'admin_manual_%'\n          OR e.reason LIKE "
    "'ADMIN_%'\n          OR COALESCE(e.meta, '{}')::jsonb ->> "
    "'source'\n             = 'admin_manual_bank_transfer'\n      )\n"
    ')\n\nSELECT\n    source,\n    event_id,\n    global_id,\n    '
    'username,\n    amount,\n    reason,\n    admin_global_id,\n    '
    'created_at\nFROM bonus_events\nWHERE (CAST(:global_id AS BIGINT) '
    'IS NULL OR global_id = :global_id)\n  AND (CAST(:date_from AS '
    'TIMESTAMPTZ) IS NULL OR created_at >= :date_from)\n  AND '
    '(CAST(:date_to AS TIMESTAMPTZ) IS NULL OR created_at <= '
    ":date_to)\n  AND (:source = 'all' OR source = :source)\nORDER BY "
    'created_at DESC, event_id DESC\nLIMIT :limit OFFSET :offset\n'
)


async def read_activity_items(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(_BONUS_ITEMS_SQL), params)
