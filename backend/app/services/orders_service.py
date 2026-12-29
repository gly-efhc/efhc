(
    'Read-only доступ к historical/internal строкам ShopOrder.\n\nВсе '
    'активные записи магазина принадлежат canonical shop/browser-shop\n'
    'сервисам. Этот модуль намеренно не предоставляет write-path для '
    'платежей,\nостатков или NFT.\n'
)

from __future__ import annotations

from app.crud import order_crud as crud
from app.models.shop_models import ShopOrder
from sqlalchemy.ext.asyncio import AsyncSession


async def get_order(
    session: AsyncSession,
    *,
    order_id: int,
) -> ShopOrder | None:
    """Вернуть один заказ по primary key."""
    return await crud.read_order_primary_key(session, order_id)


async def list_user_orders(
    session: AsyncSession,
    *,
    global_id: int,
    limit: int = 50,
) -> list[ShopOrder]:
    """Вернуть последние заказы canonical account owner."""
    result = await crud.read_user_orders_desc(session, global_id, limit)
    return list(result.scalars().all())


__all__ = ["get_order", "list_user_orders"]
