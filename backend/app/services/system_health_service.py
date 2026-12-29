from __future__ import annotations

from app.crud import system_health_crud as crud
from sqlalchemy.ext.asyncio import AsyncSession


async def ping(db: AsyncSession) -> None:
    await crud.ping(db)


async def migration_version(db: AsyncSession):
    return await crud.migration_version(db)


async def watcher_latest(db: AsyncSession):
    return await crud.watcher_latest(db)


async def withdraw_columns(
    db: AsyncSession, *, schema: str
) -> set[str]:
    return await crud.withdraw_columns(db, schema=schema)
