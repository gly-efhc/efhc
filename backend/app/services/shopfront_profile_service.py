from __future__ import annotations

from app.crud.shopfront_profile_crud import read_latest_withdraw
from sqlalchemy.ext.asyncio import AsyncSession


async def get_latest_withdraw(db: AsyncSession, *, global_id: str):
    return await read_latest_withdraw(db, global_id=global_id)
