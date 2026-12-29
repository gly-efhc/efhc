from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def read_notification_language_meta(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "SELECT meta FROM efhc_core.users "
            "WHERE global_id = :global_id LIMIT 1"
        ),
        params,
    )


async def write_notification_state(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "UPDATE efhc_core.shop_orders "
            "SET extra = CAST(:extra_json AS jsonb), "
            "updated_at = NOW() "
            "WHERE id = :oid"
        ),
        params,
    )


async def read_notification_candidates(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "SELECT id, global_id, status, "
            "payment_error_"
            "log, extra "
            "FROM efhc_core.shop_orders "
            "WHERE global_id IS NOT NULL "
            "ORDER BY updated_at ASC, id ASC "
            "LIMIT :lim"
        ),
        params,
    )
