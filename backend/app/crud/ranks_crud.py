from __future__ import annotations

from app.crud.temporal_energy_projection import (
    read_projected_live_rank,
    stream_live_rank_snapshot,
    write_projected_daily_ranks,
)
from app.lib.time import utcnow
from app.models.identity_models import UserIdentity
from app.models.user_models import User
from sqlalchemy import and_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

_SQL_TOP = text(
    """
    SELECT u.global_id, u.username, u.is_vip,
           COALESCE(u.total_generated_kwh, 0),
           u.rank_position,
           COALESCE(u.meta->>'temporal_energy_enabled','false')='true'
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
           COALESCE(u.total_generated_kwh, 0),
           u.rank_position,
           COALESCE(u.meta->>'temporal_energy_enabled','false')='true'
      FROM efhc_core.users u
     WHERE COALESCE(u.is_active, true) = true
       AND u.rank_position IS NOT NULL
       AND (u.rank_position, u.global_id) > (:pos, :global_id)
     ORDER BY u.rank_position ASC, u.global_id ASC
     LIMIT :limit
    """
)

_SQL_CONTEXT_FOR_OWNER = text(
    
        '\n    WITH owner_rank AS (\n        SELECT '
        'global_id,rank_position\n        FROM efhc_core.users\n       '
        ' WHERE global_id=:global_id\n          AND '
        'COALESCE(is_active,true) AND rank_position IS NOT NULL\n    '
        '), neighbors AS (\n        SELECT global_id,rank_position '
        'FROM owner_rank\n        UNION ALL\n        SELECT '
        'previous.global_id,previous.rank_position FROM owner_rank o\n '
        '       CROSS JOIN LATERAL (\n            SELECT '
        'u.global_id,u.rank_position FROM efhc_core.users u\n          '
        '  WHERE COALESCE(u.is_active,true) AND u.rank_position IS NOT '
        'NULL\n              AND (u.rank_position,u.global_id)<(o.rank_'
        'position,o.global_id)\n            ORDER BY u.rank_position '
        'DESC,u.global_id DESC LIMIT :radius\n        ) previous\n     '
        '   UNION ALL\n        SELECT following.global_id,following.ran'
        'k_position FROM owner_rank o\n        CROSS JOIN LATERAL (\n  '
        '          SELECT u.global_id,u.rank_position FROM '
        'efhc_core.users u\n            WHERE '
        'COALESCE(u.is_active,true) AND u.rank_position IS NOT NULL\n  '
        '            AND (u.rank_position,u.global_id)>(o.rank_position'
        ',o.global_id)\n            ORDER BY '
        'u.rank_position,u.global_id LIMIT :radius\n        ) '
        'following\n    )\n    SELECT u.global_id,u.username,u.is_vip,'
        '\n           COALESCE(u.total_generated_kwh,0),u.rank_position'
        ",\n           COALESCE(u.meta->>'temporal_energy_enabled','fal"
        "se')='true'\n    FROM neighbors n JOIN efhc_core.users u "
        'USING(global_id)\n    ORDER BY n.rank_position,n.global_id\n  '
        '  '
    
)


_SQL_CLEAR_INACTIVE = text(
    """
    UPDATE efhc_core.users
       SET rank_position = NULL,
           rank_calculated_at = NULL
     WHERE COALESCE(is_active, true) = false
       AND (
           rank_position IS NOT NULL
           OR rank_calculated_at IS NOT NULL
       )
    """
)


async def clear_inactive_ranks(db: AsyncSession):
    return await db.execute(_SQL_CLEAR_INACTIVE)


async def write_current_ranks(db: AsyncSession, snapshot_at):
    return await write_projected_daily_ranks(db, as_of=snapshot_at)


async def count_active_users(db: AsyncSession):
    return await db.execute(
        text(
            
                'SELECT COUNT(*) FROM efhc_core.users WHERE '
                'COALESCE(is_active, true) = true'
            
        )
    )


async def read_current_owner(db: AsyncSession, global_id: int):
    return await db.execute(
        text(
            "SELECT global_id, username, is_vip, "
            "COALESCE(total_generated_kwh, 0), rank_position, "
            "COALESCE(meta->>'temporal_energy_enabled','false')='true' "
            "FROM efhc_core.users WHERE global_id = :global_id "
            "AND COALESCE(is_active, true) = true "
            "AND rank_position IS NOT NULL LIMIT 1"
        ),
        {"global_id": global_id},
    )


async def read_current_top(db: AsyncSession, limit: int):
    return await db.execute(_SQL_TOP, {"limit": limit})


_SQL_PAGE_BEFORE = text(
    str(_SQL_PAGE_AFTER)
    .replace(" > (:pos, :global_id)", " < (:pos, :global_id)")
    .replace("ASC", "DESC")
)


async def read_current_page(
    db: AsyncSession, params: dict, *, after: bool, before: bool = False
):
    return await db.execute(
        _SQL_PAGE_BEFORE
        if before
        else (_SQL_PAGE_AFTER if after else _SQL_TOP),
        params,
    )


async def read_owner_context(
    db: AsyncSession, global_id: int, radius: int
):
    return await db.execute(
        _SQL_CONTEXT_FOR_OWNER,
        {"global_id": global_id, "radius": radius},
    )


async def read_meta(db: AsyncSession, time_key: str, total_key: str):
    return await db.execute(
        text(
            "SELECT key, value FROM efhc_core.app_settings "
            "WHERE key IN (:time_key, :total_key)"
        ),
        {"time_key": time_key, "total_key": total_key},
    )


async def read_hourly_claim(db: AsyncSession, key: str):
    return await db.execute(
        text(
            
                'SELECT value FROM efhc_core.app_settings WHERE key = '
                ':key LIMIT 1'
            
        ),
        {"key": key},
    )


async def write_setting(db: AsyncSession, key: str, value: str):
    sql = text(
        
            'INSERT INTO efhc_core.app_settings (key, value) VALUES '
            '(:key, :value) ON CONFLICT (key) DO UPDATE SET value = '
            'EXCLUDED.value, updated_at = now()'
        
    )
    return await db.execute(sql, {"key": key, "value": value})


async def read_live_top(db: AsyncSession, limit: int, *, as_of=None):
    return await read_projected_live_rank(
        db, as_of=as_of or utcnow(), limit=limit
    )


async def read_live_owner(
    db: AsyncSession, global_id: int, *, as_of=None
):
    return await read_projected_live_rank(
        db, as_of=as_of or utcnow(), global_id=global_id
    )



async def stream_current_rank_snapshot(db: AsyncSession, *, as_of):
    return await stream_live_rank_snapshot(db, as_of=as_of)


async def read_live_rank_profiles(db: AsyncSession, global_ids: list[int]):
    return await db.execute(
        text("""
        SELECT global_id,username,is_vip FROM efhc_core.users
        WHERE global_id=ANY(CAST(:global_ids AS bigint[]))
        """),
        {"global_ids": global_ids},
    )


async def try_advisory_xact_lock(db: AsyncSession, key: int):
    return await db.execute(
        text("SELECT pg_try_advisory_xact_lock(:key)"),
        {"key": key},
    )


async def read_rank_avatar_rows(
    db: AsyncSession, global_ids: list[int]
):
    return await db.execute(
        select(User.global_id, User.meta, UserIdentity)
        .outerjoin(
            UserIdentity,
            and_(
                UserIdentity.global_id == User.global_id,
                UserIdentity.is_verified.is_(True),
                UserIdentity.status == "active",
            ),
        )
        .where(User.global_id.in_(global_ids))
    )
