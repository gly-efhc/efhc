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
    """
    WITH u AS (
        SELECT global_id, is_vip
          FROM efhc_core.users
         WHERE global_id = :global_id
           AND COALESCE(meta->>'temporal_energy_enabled','false')<>'true'
         FOR UPDATE
    ),
    params AS (
        SELECT CAST(:now_ts AS timestamptz) AS now_ts,
               CAST(:rate AS numeric)      AS rate
    ),
    locked AS (
        SELECT
            p.id,
            p.last_generated_at AS old_last_generated_at,
            LEAST(
                (SELECT now_ts FROM params),
                p.expires_at
            ) AS new_last_generated_at,
            TRUNC(
                EXTRACT(
                    EPOCH FROM (
                        LEAST(
                            (SELECT now_ts FROM params),
                            p.expires_at
                        ) - p.last_generated_at
                    )
                )::numeric * (SELECT rate FROM params),
                8
            ) AS add_kwh
          FROM efhc_core.panels AS p
          JOIN u ON u.global_id = p.global_id
         WHERE p.is_active = TRUE
           AND COALESCE(p.meta ->> 'protectively_voided', 'false') <> 'true'
           AND p.last_generated_at < LEAST(
               (SELECT now_ts FROM params),
               p.expires_at
           )
         FOR UPDATE
    ),
    upd AS (
        UPDATE efhc_core.panels AS p
           SET last_generated_at = l.new_last_generated_at,
               generated_kwh = p.generated_kwh + l.add_kwh
          FROM locked AS l
         WHERE p.id = l.id
        RETURNING l.add_kwh
    ),
    s AS (
        SELECT COALESCE(SUM(add_kwh), 0)::numeric(30,8) AS total_add
          FROM upd
    )
    UPDATE efhc_core.users AS us
       SET total_generated_kwh = COALESCE(us.total_generated_kwh, 0)
                               + (SELECT total_add FROM s),
           last_sync_at        = (SELECT now_ts FROM params),
           updated_at          = NOW()
     WHERE us.global_id = :global_id AND EXISTS (SELECT 1 FROM u)
    RETURNING (SELECT total_add FROM s) AS total_add;
    """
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
            """
                        SELECT p.id,
                               p.global_id,
                               p.last_generated_at,
                               p.expires_at,
                               u.is_vip
                          FROM efhc_core.panels p
                          JOIN efhc_core.users u
                            ON u.global_id = p.global_id
                         WHERE p.id = :pid
                           AND COALESCE(u.meta->>'temporal_energy_enabled','false')<>'true'
                           AND p.is_active = TRUE
                           AND COALESCE(p.meta ->> 'protectively_voided', 'false') <> 'true'
                           AND p.last_generated_at < LEAST(
                               NOW(),
                               p.expires_at
                           )
                         FOR UPDATE SKIP LOCKED
                    """
        ),
        params,
    )


async def bulk_generate_user(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(_BULK_GENERATE_USER_SQL, params)


async def read_vip_for_update(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            "SELECT is_vip, COALESCE(meta->>'temporal_energy_enabled','false')='true' FROM efhc_core.users "
            "WHERE global_id = :global_id FOR UPDATE"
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
            "SELECT is_vip, COALESCE(meta->>'temporal_energy_enabled','false')='true' FROM efhc_core.users "
            "WHERE global_id = :global_id"
        ),
        params,
    )


async def count_pending_panels(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT COUNT(1)
                  FROM efhc_core.panels p
                 WHERE p.global_id = :global_id
                   AND p.is_active = TRUE
                   AND COALESCE(p.meta ->> 'protectively_voided', 'false') <> 'true'
                   AND p.last_generated_at < LEAST(
                       CAST(:now_ts AS timestamptz),
                       p.expires_at
                   )
                """
        ),
        params,
    )
