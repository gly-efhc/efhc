from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def enqueue_resync(
    db: AsyncSession, *, global_id: int, reason: str, minutes: int
):
    row = await db.execute(
        text("""
            INSERT INTO efhc_core.scheduler_task_log
                (
                    task_name,
                    status,
                    error_text,
                    payload,
                    retry_time,
                    executed_at,
                    duration_sec,
                    created_at,
                    updated_at
                )
            VALUES
                ('resync_user_energy', 'queued', :err,
                 jsonb_build_object('global_id', :global_id),
                 NOW() + (:min || ' minutes')::interval,
                 NULL, NULL, NOW(), NOW())
            RETURNING id
            """),
        {
            "err": reason[:500],
            "global_id": int(global_id),
            "min": int(minutes),
        },
    )
    rid = row.fetchone()
    return rid


async def read_profile(db: AsyncSession, *, global_id: int):
    row = await db.execute(
        text(
            
                '\n            SELECT\n              u.username,\n     '
                '         COALESCE(u.is_vip, FALSE) AS is_vip,\n       '
                '       EXISTS(\n                SELECT 1\n            '
                '    FROM efhc_core.panels p\n                WHERE '
                'p.global_id = u.global_id\n                  AND '
                'p.is_active = TRUE\n                  AND '
                "COALESCE(p.meta ->> 'protectively_voided', 'false') "
                "<> 'true'\n                LIMIT 1\n              ) "
                'AS has_activ,\n              COALESCE(u.main_balance, '
                '0) AS main_balance,\n              '
                'COALESCE(u.bonus_balance, 0) AS bonus_balance,\n      '
                '        COALESCE(u.available_kwh, 0) AS '
                'available_kwh,\n              '
                'COALESCE(u.total_generated_kwh, 0)\n                '
                'AS total_generated_kwh,\n              u.global_id,\n '
                "             COALESCE(u.meta->>'temporal_energy_enable"
                "d','false')='true',\n              np.enabled, "
                'np.language, np.revision\n            FROM '
                'efhc_core.users u\n            LEFT JOIN '
                'efhc_core.user_notification_preferences np\n          '
                '    ON np.global_id = u.global_id\n            WHERE '
                'u.global_id = :global_id\n            LIMIT 1\n       '
                '     '
            
        ),
        {"global_id": int(global_id)},
    )
    record = row.fetchone()
    return record


async def read_db_now(db: AsyncSession):
    now_row = await db.execute(
        text(
            "SELECT EXTRACT(EPOCH FROM NOW())::bigint, "
            "NOW()::timestamptz"
        )
    )
    now_pair = now_row.fetchone()
    return now_pair
