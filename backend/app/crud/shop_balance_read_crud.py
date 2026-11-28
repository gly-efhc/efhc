from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def read_balances(db: AsyncSession, *, global_id: int):
    row = await db.execute(
        text(
            """
            SELECT
              COALESCE(u.main_balance, 0)::numeric,
              COALESCE(u.bonus_balance, 0)::numeric
            FROM efhc_core.users u
            WHERE u.global_id = :global_id
            LIMIT 1
            """
        ),
        {"global_id": int(global_id)},
    )
    rec = row.fetchone()
    return rec
