from __future__ import annotations

from sqlalchemy import and_, select, text
from app.models.user_models import User
from app.models.identity_models import UserIdentity
from sqlalchemy.ext.asyncio import AsyncSession

_SQL_TOP = text(
    """
    SELECT u.global_id, u.username, u.is_vip,
           COALESCE(u.rank_score_kwh, u.total_generated_kwh, 0),
           u.rank_position
      FROM efhc_core.users u
     WHERE COALESCE(u.is_active, true) = true
       AND u.rank_position IS NOT NULL
     ORDER BY u.rank_position ASC, u.global_id ASC
     LIMIT :limit
    """
)

_SQL_PAGE_AFTER = text(
    """
    SELECT u.global_id, u.username, u.is_vip,
           COALESCE(u.rank_score_kwh, u.total_generated_kwh, 0),
           u.rank_position
      FROM efhc_core.users u
     WHERE COALESCE(u.is_active, true) = true
       AND u.rank_position IS NOT NULL
       AND (u.rank_position, u.global_id) > (:pos, :global_id)
     ORDER BY u.rank_position ASC, u.global_id ASC
     LIMIT :limit
    """
)

_SQL_CONTEXT_FOR_OWNER = text(
    """
    WITH owner_rank AS (
        SELECT rank_position
          FROM efhc_core.users
         WHERE global_id = :global_id
           AND COALESCE(is_active, true) = true
           AND rank_position IS NOT NULL
         LIMIT 1
    )
    SELECT u.global_id, u.username, u.is_vip,
           COALESCE(u.rank_score_kwh, u.total_generated_kwh, 0),
           u.rank_position
      FROM efhc_core.users u
     WHERE COALESCE(u.is_active, true) = true
       AND u.rank_position IS NOT NULL
       AND u.rank_position BETWEEN
           GREATEST((SELECT rank_position FROM owner_rank) - :radius, 1)
           AND (SELECT rank_position FROM owner_rank) + :radius
     ORDER BY u.rank_position ASC, u.global_id ASC
    """
)

_SQL_LIVE_TOP = text(
    """
    SELECT ranked.global_id, ranked.username, ranked.is_vip,
           ranked.total_generated_kwh, ranked.rank_position
      FROM (
        SELECT u.global_id, u.username, u.is_vip,
               COALESCE(u.total_generated_kwh, 0) AS total_generated_kwh,
               DENSE_RANK() OVER (
                   ORDER BY COALESCE(u.total_generated_kwh, 0) DESC
               ) AS rank_position
          FROM efhc_core.users u
         WHERE COALESCE(u.is_active, true) = true
      ) ranked
     ORDER BY ranked.rank_position ASC, ranked.global_id ASC
     LIMIT :limit
    """
)

_SQL_LIVE_OWNER = text(
    """
    SELECT ranked.global_id, ranked.username, ranked.is_vip,
           ranked.total_generated_kwh, ranked.rank_position
      FROM (
        SELECT u.global_id, u.username, u.is_vip,
               COALESCE(u.total_generated_kwh, 0) AS total_generated_kwh,
               DENSE_RANK() OVER (
                   ORDER BY COALESCE(u.total_generated_kwh, 0) DESC
               ) AS rank_position
          FROM efhc_core.users u
         WHERE COALESCE(u.is_active, true) = true
      ) ranked
     WHERE ranked.global_id = :global_id
     LIMIT 1
    """
)

_SQL_WRITE_CURRENT = text(
    """
    WITH ranked AS (
        SELECT u.global_id,
               COALESCE(u.total_generated_kwh, 0) AS score_kwh,
               DENSE_RANK() OVER (
                   ORDER BY COALESCE(u.total_generated_kwh, 0) DESC
               ) AS rank_position
          FROM efhc_core.users u
         WHERE COALESCE(u.is_active, true) = true
    )
    UPDATE efhc_core.users AS target
       SET rank_position = ranked.rank_position,
           rank_score_kwh = ranked.score_kwh,
           rank_calculated_at = :snapshot_at
      FROM ranked
     WHERE target.global_id = ranked.global_id
    """
)

_SQL_CLEAR_INACTIVE = text(
    """
    UPDATE efhc_core.users
       SET rank_position = NULL,
           rank_score_kwh = NULL,
           rank_calculated_at = NULL
     WHERE COALESCE(is_active, true) = false
       AND (
           rank_position IS NOT NULL
           OR rank_score_kwh IS NOT NULL
           OR rank_calculated_at IS NOT NULL
       )
    """
)


async def clear_inactive_ranks(db: AsyncSession):
    return await db.execute(_SQL_CLEAR_INACTIVE)


async def write_current_ranks(db: AsyncSession, snapshot_at):
    return await db.execute(_SQL_WRITE_CURRENT, {"snapshot_at": snapshot_at})


async def count_active_users(db: AsyncSession):
    return await db.execute(text("SELECT COUNT(*) FROM efhc_core.users WHERE COALESCE(is_active, true) = true"))


async def read_current_owner(db: AsyncSession, global_id: int):
    return await db.execute(
        text(
            "SELECT global_id, username, is_vip, "
            "COALESCE(rank_score_kwh, total_generated_kwh, 0), rank_position "
            "FROM efhc_core.users WHERE global_id = :global_id "
            "AND COALESCE(is_active, true) = true "
            "AND rank_position IS NOT NULL LIMIT 1"
        ),
        {"global_id": global_id},
    )


async def read_current_top(db: AsyncSession, limit: int):
    return await db.execute(_SQL_TOP, {"limit": limit})


async def read_current_page(db: AsyncSession, params: dict, *, after: bool):
    return await db.execute(_SQL_PAGE_AFTER if after else _SQL_TOP, params)


async def read_owner_context(db: AsyncSession, global_id: int, radius: int):
    return await db.execute(_SQL_CONTEXT_FOR_OWNER, {"global_id": global_id, "radius": radius})


async def read_meta(db: AsyncSession, time_key: str, total_key: str):
    return await db.execute(
        text(
            "SELECT key, value FROM efhc_core.app_settings "
            "WHERE key IN (:time_key, :total_key)"
        ),
        {"time_key": time_key, "total_key": total_key},
    )


async def read_daily_claim(db: AsyncSession, key: str):
    return await db.execute(
        text("SELECT value FROM efhc_core.app_settings WHERE key = :key LIMIT 1"),
        {"key": key},
    )


async def write_setting(db: AsyncSession, key: str, value: str):
    sql = text(
        "INSERT INTO efhc_core.app_settings (key, value) VALUES (:key, :value) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"
    )
    return await db.execute(sql, {"key": key, "value": value})


async def read_live_top(db: AsyncSession, limit: int):
    return await db.execute(_SQL_LIVE_TOP, {"limit": limit})


async def read_live_owner(db: AsyncSession, global_id: int):
    return await db.execute(_SQL_LIVE_OWNER, {"global_id": global_id})


async def try_advisory_xact_lock(db: AsyncSession, key: int):
    return await db.execute(
        text("SELECT pg_try_advisory_xact_lock(:key)"),
        {"key": key},
    )


async def read_rank_avatar_rows(db: AsyncSession, global_ids: list[int]):
    return await db.execute(
        select(User.global_id, User.meta, UserIdentity)
        .outerjoin(UserIdentity, and_(
            UserIdentity.global_id == User.global_id,
            UserIdentity.is_verified.is_(True),
            UserIdentity.status == "active",
        ))
        .where(User.global_id.in_(global_ids))
    )
