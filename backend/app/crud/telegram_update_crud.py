(
    'Compatibility receipt storage, separate from authoritative '
    'webhook dedupe.'
)

from __future__ import annotations

from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_TG_UPDATES_LOG_SQL = """
INSERT INTO tg_updates_log (update_id, received_at)
VALUES (:update_id, :ts)
ON CONFLICT (update_id) DO NOTHING
"""


async def insert_update_receipt(
    db: AsyncSession, *, update_id: int, received_at: datetime
):
    return await db.execute(
        text(_TG_UPDATES_LOG_SQL),
        {"update_id": update_id, "ts": received_at},
    )
