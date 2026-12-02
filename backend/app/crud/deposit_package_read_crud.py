from __future__ import annotations

from app.models.shop_models import ShopItem
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def read_active_packages(db: AsyncSession):
    stmt = (
        select(ShopItem)
        .where(ShopItem.is_active.is_(True))
        .where(ShopItem.quantity_efhc.is_not(None))
        .order_by(ShopItem.id.asc())
    )
    rows = (await db.execute(stmt)).scalars().all()

    return rows
