from __future__ import annotations

from app.deps import d8
from app.crud.deposit_package_read_crud import read_active_packages
from sqlalchemy.ext.asyncio import AsyncSession


async def list_package_items(db: AsyncSession) -> list[dict]:
    rows = await read_active_packages(db)
    items = []
    for obj in rows:
        extra = obj.extra or {}
        asset = str(extra.get("asset") or "TON").upper()
        price_asset_d8 = extra.get("price_asset_d8")
        if price_asset_d8 is None:
            # Если цена не задана — не показываем позицию в депозит-
            # пакетах.
            continue
        items.append(
            {
                "id": int(obj.id),
                "title": str(obj.title or ""),
                "asset": asset,
                "price_asset_d8": str(d8(price_asset_d8)),
                # quantity_efhc хранится как Decimal(30,8) — это и есть
                # d8.
                "efhc_amount_d8": str(d8(obj.quantity_efhc)),
                "is_active": bool(obj.is_active),
            }
        )

    return items
