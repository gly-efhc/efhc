from __future__ import annotations

from app.identity.types import global_id_to_database, parse_global_id
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def set_active(
    db: AsyncSession, *, global_id: str, is_active: bool
) -> bool:
    sql = text("""
        UPDATE efhc_core.users
        SET
            is_active = :is_active,
            updated_at = NOW() AT TIME ZONE 'UTC'
        WHERE global_id = :global_id
        """)
    res = await db.execute(
        sql,
        {"global_id": int(global_id), "is_active": is_active},
    )
    return res.__dict__.get("rowcount") != 0


async def revoke_sessions(db: AsyncSession, *, global_id: str) -> None:
    await db.execute(
        text(
            """
            UPDATE efhc_core.auth_sessions
               SET status = 'revoked',
                   revoked_at = NOW() AT TIME ZONE 'UTC',
                   updated_at = NOW() AT TIME ZONE 'UTC'
             WHERE global_id = :global_id
               AND status = 'active'
               AND revoked_at IS NULL
            """
        ),
        {"global_id": int(global_id)},
    )


async def read_existing_global_id(
    db: AsyncSession, *, global_id_text: str
):
    stored_global_id = await db.scalar(
        text(
            "SELECT global_id FROM efhc_core.users "
            "WHERE global_id = :global_id LIMIT 1"
        ),
        {
            "global_id": global_id_to_database(
                parse_global_id(global_id_text)
            )
        },
    )
    return stored_global_id
