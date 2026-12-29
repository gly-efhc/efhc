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
            """
            SELECT
              u.username,
              COALESCE(u.is_vip, FALSE) AS is_vip,
              EXISTS(
                SELECT 1
                FROM efhc_core.panels p
                WHERE p.global_id = u.global_id
                  AND p.is_active = TRUE
                  AND COALESCE(p.meta ->> 'protectively_voided', 'false') <> 'true'
                LIMIT 1
              ) AS has_activ,
              COALESCE(u.main_balance, 0) AS main_balance,
              COALESCE(u.bonus_balance, 0) AS bonus_balance,
              COALESCE(u.available_kwh, 0) AS available_kwh,
              COALESCE(u.total_generated_kwh, 0)
                AS total_generated_kwh,
              u.global_id,
              COALESCE(u.meta->>'temporal_energy_enabled','false')='true',
              np.enabled, np.language, np.revision
            FROM efhc_core.users u
            LEFT JOIN efhc_core.user_notification_preferences np
              ON np.global_id = u.global_id
            WHERE u.global_id = :global_id
            LIMIT 1
            """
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
