from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# --------------------------------------------------------------------
# SQL-фрагменты (намеренно простые и прозрачные)
# --------------------------------------------------------------------

# Выборка пачки активных панелей, у которых есть что догенерировать,
# c блокировкой и пропуском занятых строк (SKIP LOCKED).
_SELECT_PANELS_BATCH_SQL = text(
    """
            SELECT p.id,
           p.global_id,
           p.last_generated_at,
           p.expires_at,
           u.is_vip
      FROM efhc_core.panels AS p
      JOIN efhc_core.users AS u ON u.global_id = p.global_id
     WHERE p.is_active = TRUE
       AND COALESCE(u.meta->>'temporal_energy_enabled','false')<>'true'
       AND COALESCE(p.meta ->> 'protectively_voided', 'false') <> 'true'
       AND p.last_generated_at < LEAST(NOW(), p.expires_at)
     ORDER BY p.last_generated_at ASC
     FOR UPDATE SKIP LOCKED
     LIMIT :lim
    """
)

# Обновление панели: фиксируем last_generated_at и прирост по панели.
# панели)
_UPDATE_PANEL_ONE_SQL = text(
    """
            UPDATE efhc_core.panels
       SET last_generated_at = :new_ts,
           generated_kwh     = generated_kwh + :add_kwh
     WHERE id = :pid
    """
)

# Пакетное обновление пользовательской энергии (по накопленным суммам)
_UPDATE_USER_ENERGY_SQL = text(
    """
            UPDATE efhc_core.users
       SET total_generated_kwh = COALESCE(total_generated_kwh, 0)
                               + :add_kwh,
           updated_at          = NOW()
     WHERE global_id = :global_id
    """
)

# Выбор всех активных панелей конкретного пользователя под «догон»
_SELECT_USER_PANELS_SQL = text(
    """
            SELECT p.id, p.last_generated_at, p.expires_at, u.is_vip
      FROM efhc_core.panels p
      JOIN efhc_core.users u ON u.global_id = p.global_id
     WHERE p.global_id = :global_id
       AND p.is_active = TRUE
       AND COALESCE(p.meta ->> 'protectively_voided', 'false') <> 'true'
       AND p.last_generated_at < LEAST(NOW(), p.expires_at)
     ORDER BY p.last_generated_at ASC
     FOR UPDATE SKIP LOCKED
    """
)

# Быстрый bulk-догон пользователя (панели + users через CTE).
# Важно:
# • формула строго per-second (rate), без «суточных» значений;
# • округление вниз до 8 знаков: SQL trunc(..., 8).
# • от гонок: блокируем строку пользователя (FOR UPDATE) в CTE u.
_BULK_GENERATE_USER_SQL = text(
    
        '\n    WITH u AS (\n        SELECT global_id, is_vip\n         '
        ' FROM efhc_core.users\n         WHERE global_id = :global_id\n'
        "           AND COALESCE(meta->>'temporal_energy_enabled','fals"
        "e')<>'true'\n         FOR UPDATE\n    ),\n    params AS (\n   "
        '     SELECT CAST(:now_ts AS timestamptz) AS now_ts,\n         '
        '      CAST(:rate AS numeric)      AS rate\n    ),\n    locked '
        'AS (\n        SELECT\n            p.id,\n            '
        'p.last_generated_at AS old_last_generated_at,\n            '
        'LEAST(\n                (SELECT now_ts FROM params),\n        '
        '        p.expires_at\n            ) AS '
        'new_last_generated_at,\n            TRUNC(\n                '
        'EXTRACT(\n                    EPOCH FROM (\n                  '
        '      LEAST(\n                            (SELECT now_ts FROM '
        'params),\n                            p.expires_at\n          '
        '              ) - p.last_generated_at\n                    )\n'
        '                )::numeric * (SELECT rate FROM params),\n     '
        '           8\n            ) AS add_kwh\n          FROM '
        'efhc_core.panels AS p\n          JOIN u ON u.global_id = '
        'p.global_id\n         WHERE p.is_active = TRUE\n           '
        "AND COALESCE(p.meta ->> 'protectively_voided', 'false') <> "
        "'true'\n           AND p.last_generated_at < LEAST(\n         "
        '      (SELECT now_ts FROM params),\n               '
        'p.expires_at\n           )\n         FOR UPDATE\n    ),\n    '
        'upd AS (\n        UPDATE efhc_core.panels AS p\n           '
        'SET last_generated_at = l.new_last_generated_at,\n            '
        '   generated_kwh = p.generated_kwh + l.add_kwh\n          '
        'FROM locked AS l\n         WHERE p.id = l.id\n        '
        'RETURNING l.add_kwh\n    ),\n    s AS (\n        SELECT '
        'COALESCE(SUM(add_kwh), 0)::numeric(30,8) AS total_add\n       '
        '   FROM upd\n    )\n    UPDATE efhc_core.users AS us\n       '
        'SET total_generated_kwh = COALESCE(us.total_generated_kwh, '
        '0)\n                               + (SELECT total_add FROM '
        's),\n           last_sync_at        = (SELECT now_ts FROM '
        'params),\n           updated_at          = NOW()\n     WHERE '
        'us.global_id = :global_id AND EXISTS (SELECT 1 FROM u)\n    '
        'RETURNING (SELECT total_add FROM s) AS total_add;\n    '
    
)


async def select_panels_batch(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(_SELECT_PANELS_BATCH_SQL, params)


async def update_panel_generation(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(_UPDATE_PANEL_ONE_SQL, params)


async def update_user_generation(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(_UPDATE_USER_ENERGY_SQL, params)


async def select_panel_for_fallback(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                '\n                        SELECT p.id,\n              '
                '                 p.global_id,\n                       '
                '        p.last_generated_at,\n                        '
                '       p.expires_at,\n                               '
                'u.is_vip\n                          FROM '
                'efhc_core.panels p\n                          JOIN '
                'efhc_core.users u\n                            ON '
                'u.global_id = p.global_id\n                         '
                'WHERE p.id = :pid\n                           AND '
                "COALESCE(u.meta->>'temporal_energy_enabled','false')<>"
                "'true'\n                           AND p.is_active = "
                'TRUE\n                           AND COALESCE(p.meta '
                "->> 'protectively_voided', 'false') <> 'true'\n       "
                '                    AND p.last_generated_at < LEAST(\n'
                '                               NOW(),\n               '
                '                p.expires_at\n                        '
                '   )\n                         FOR UPDATE SKIP '
                'LOCKED\n                    '
            
        ),
        params,
    )


async def bulk_generate_user(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(_BULK_GENERATE_USER_SQL, params)


async def read_vip_for_update(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            
                "SELECT is_vip, COALESCE(meta->>'temporal_energy_enable"
                "d','false')='true' FROM efhc_core.users WHERE "
                'global_id = :global_id FOR UPDATE'
            
        ),
        params,
    )


async def write_vip_state(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            UPDATE efhc_core.users
               SET is_vip = :flag,
                   vip_since = CASE
                       WHEN :flag = TRUE AND :old_flag = FALSE THEN :now
                       WHEN :flag = FALSE THEN NULL
                       ELSE vip_since
                   END,
                   vip_checked_at = :now,
                   updated_at = :now
             WHERE global_id = :global_id
            """
        ),
        params,
    )


async def read_vip(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            
                "SELECT is_vip, COALESCE(meta->>'temporal_energy_enable"
                "d','false')='true' FROM efhc_core.users WHERE "
                'global_id = :global_id'
            
        ),
        params,
    )


async def count_pending_panels(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                '\n            SELECT COUNT(1)\n                  FROM '
                'efhc_core.panels p\n                 WHERE '
                'p.global_id = :global_id\n                   AND '
                'p.is_active = TRUE\n                   AND '
                "COALESCE(p.meta ->> 'protectively_voided', 'false') "
                "<> 'true'\n                   AND p.last_generated_at "
                '< LEAST(\n                       CAST(:now_ts AS '
                'timestamptz),\n                       p.expires_at\n  '
                '                 )\n                '
            
        ),
        params,
    )
