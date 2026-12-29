from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def read_status_counts(db: AsyncSession, *, hours: int):
    q = text(
        """
        SELECT status, COUNT(*) AS cnt
          FROM efhc_core.ton_inbox_logs
         WHERE created_at >= NOW() -
               make_interval(hours => CAST(:hours AS integer))
         GROUP BY status
        """
    )
    rows = (await db.execute(q, {"hours": int(hours)})).all()
    return rows


async def read_unmatched_counts(db: AsyncSession, *, hours: int):
    q2 = text(
        """
        SELECT reason, COUNT(*) AS cnt
          FROM efhc_core.unmatched_incoming
         WHERE created_at >= NOW() -
               make_interval(hours => CAST(:hours AS integer))
         GROUP BY reason
        """
    )
    rows2 = (await db.execute(q2, {"hours": int(hours)})).all()
    return rows2
