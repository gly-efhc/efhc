from __future__ import annotations

from app.crud.exchange_history_read_crud import read_exchange_history
from sqlalchemy.ext.asyncio import AsyncSession


async def list_exchange_history(
    db: AsyncSession,
    *,
    global_id: int,
    limit: int,
    ts_lt: int | None,
    id_lt: int | None,
):
    return await read_exchange_history(
        db, global_id=global_id, limit=limit, ts_lt=ts_lt, id_lt=id_lt
    )
