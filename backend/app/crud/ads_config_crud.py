from __future__ import annotations

from app.models.ads_models import AdProviderConfig
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def read_provider_config(db: AsyncSession, code: str):
    return await db.execute(
        select(AdProviderConfig).where(AdProviderConfig.code == code)
    )


async def read_provider_configs(db: AsyncSession, order: list[str]):
    return await db.execute(
        select(AdProviderConfig).where(AdProviderConfig.code.in_(order))
    )
