from __future__ import annotations

from app.crud.withdraw_detail_read_crud import read_withdraw_detail
from sqlalchemy.ext.asyncio import AsyncSession


async def get_withdraw_detail_row(
    db: AsyncSession, *, request_id: int, global_id: int
):
    return await read_withdraw_detail(
        db, request_id=request_id, global_id=global_id
    )
