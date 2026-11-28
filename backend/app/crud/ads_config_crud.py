from __future__ import annotations

from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.ads_models import AdProviderConfig
from sqlalchemy import select


async def read_provider_config(db: AsyncSession, code: str):
    return await db.execute(select(AdProviderConfig).where(AdProviderConfig.code == code))


async def read_provider_configs(db: AsyncSession, order: list[str]):
    return await db.execute(select(AdProviderConfig).where(AdProviderConfig.code.in_(order)))
