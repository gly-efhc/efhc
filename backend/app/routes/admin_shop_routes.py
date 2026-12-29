# backend/app/routes/admin_shop_routes.py
# ======================================================================
# EFHC Bot — административные маршруты Shop
# ----------------------------------------------------------------------
# Назначение:
# Admin-layer для `/admin/shop`. Hub manager вынесен в
# отдельный router module и не вкладывается в shop router.
#
# Канон:
# • Только global_id во внешнем слое.
# ======================================================================

from __future__ import annotations

from typing import Annotated, Any, cast

from app.core.logging_core import get_logger
from app.deps import get_db, require_admin, require_admin_write
from app.domain.finance.shop_prices import (
    SHOP_PRICE_ERROR_CODES,
)
from app.identity.api_contract import ApiExternalGlobalId
from app.schemas.admin.admin_shop_api_schemas import (
    AdminOrderOut,
    AdminOwnedVipNumbersOut,
    AdminShopItemOut,
    AdminShopItemUpsertIn,
    DeleteItemIn,
    NftRequestDecisionIn,
    SetItemStatusIn,
    SetPriceIn,
)
from app.schemas.id_schemas import ApiLifetimeId
from app.services.admin.admin_shop_service import (
    admin_delete_item,
    admin_list_items,
    admin_list_orders,
    admin_order_status_counters,
    admin_set_item_status,
    admin_set_price,
    admin_upsert_item,
)
from app.services.admin.admin_vip_nft_service import (
    decide_vip_nft_request,
    list_vip_nft_requests,
)
from app.services.nft_check_service import (
    NftCheckError,
    NftCheckService,
)
from app.services.shop_service import list_occupied_vip_numbers
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/admin/shop", tags=["admin:shop"])
logger = get_logger(__name__)


def _order_to_out(order: dict[str, Any]) -> AdminOrderOut:
    return AdminOrderOut.model_validate({
        **order,
        "order_id": order["id"],
        "type": order["item_type"],
    })


@router.get("/orders")
async def admin_orders(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
    status: str | None = None,
    item_type: str | None = None,
    global_id: ApiExternalGlobalId | None = None,
    paid_only: bool = False,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin)],
) -> dict[str, Any]:
    """Админский список заказов магазина с курсорной пагинацией."""
    try:
        return cast(
            dict[str, Any],
            await admin_list_orders(
                db,
                limit=int(limit),
                cursor=cursor,
                status=status,
                item_type=item_type,
                paid_only=paid_only,
                global_id=(
                    int(global_id) if global_id is not None else None
                ),
            ),
        )
    except Exception:
        logger.exception("admin orders failed")
        raise HTTPException(
            status_code=500,
            detail="ADMIN_ORDERS_UNAVAILABLE",
        ) from None


@router.get("/orders/status-counters")
async def admin_shop_order_status_counters(
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin)],
    analytics_only: bool = False,
) -> dict[str, Any]:
    (
        'Глобальный Shop dashboard по всем заказам, а не только '
        'UI-странице.'
    )
    try:
        return cast(
            dict[str, Any],
            await admin_order_status_counters(
                db, analytics_only=analytics_only,
            ),
        )
    except Exception:
        logger.exception("admin order counters failed")
        raise HTTPException(
            status_code=500,
            detail="ADMIN_ORDER_COUNTERS_UNAVAILABLE",
        ) from None


@router.get("/nft-requests")
async def admin_vip_nft_requests(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
    status: str | None = None,
    global_id: ApiExternalGlobalId | None = None,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin)],
) -> dict[str, Any]:
    """Очередь оплаченных заявок на ручную выдачу VIP NFT."""

    return cast(
        dict[str, Any],
        await list_vip_nft_requests(
            db,
            limit=int(limit),
            cursor=cursor,
            status=status,
            global_id=int(global_id) if global_id is not None else None,
        ),
    )


@router.get(
    "/vip-numbers/owned",
    response_model=AdminOwnedVipNumbersOut,
    responses={
        503: {"description": "Current VIP ownership unavailable"}
    },
)
async def admin_owned_vip_numbers(
    global_id: ApiExternalGlobalId,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin)],
) -> AdminOwnedVipNumbersOut:
    """Read the complete verified VIP number set for one Global ID."""
    try:
        numbers = await NftCheckService.read_owned_vip_numbers(
            db, int(global_id)
        )
    except NftCheckError:
        raise HTTPException(
            status_code=503,
            detail="VIP_NUMBER_OWNERSHIP_UNAVAILABLE",
            headers={"Cache-Control": "no-store"},
        ) from None
    response.headers["Cache-Control"] = "no-store"
    return AdminOwnedVipNumbersOut(global_id=global_id, numbers=numbers)


@router.post("/nft-requests/{order_id}/decision")
async def admin_vip_nft_request_decision(
    order_id: ApiLifetimeId,
    payload: NftRequestDecisionIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    auth: Annotated[Any, Depends(require_admin_write)],
) -> dict[str, Any]:
    """Подтвердить фактическую выдачу NFT или отклонить заявку."""

    try:
        return cast(
            dict[str, Any],
            await decide_vip_nft_request(
                db,
                order_id=int(order_id),
                decision=payload.decision,
                reason=payload.reason,
                delivery_tx_hash=payload.delivery_tx_hash,
                actor_global_id=int(auth.global_id),
            ),
        )
    except ValueError as exc:
        code = str(exc)
        http_status = 404 if code == "NFT_REQUEST_NOT_FOUND" else 409
        raise HTTPException(
            status_code=http_status, detail=code
        ) from exc


@router.get("/vip-numbers/occupied", response_model=list[str])
async def admin_occupied_vip_numbers(
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin)],
) -> list[str]:
    """Read the occupied inventory without owner attributes."""
    return await list_occupied_vip_numbers(db)


@router.get("/items", response_model=list[AdminShopItemOut])
async def admin_items(
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin)],
) -> list[AdminShopItemOut]:
    try:
        rows = await admin_list_items(db)
        return [AdminShopItemOut.model_validate(row) for row in rows]
    except Exception:
        logger.exception("admin items failed")
        raise HTTPException(
            status_code=500,
            detail="ADMIN_ITEMS_UNAVAILABLE",
        ) from None


@router.post("/items/upsert")
async def admin_upsert_shop_item(
    payload: AdminShopItemUpsertIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin_write)],
) -> dict[str, Any]:
    try:
        return cast(
            dict[str, Any],
            await admin_upsert_item(
                db,
                code=payload.code,
                title=payload.title,
                description=payload.description,
                item_type=payload.item_type,
                quantity_efhc=payload.quantity_efhc,
                image_url=payload.image_url,
                status=payload.status,
                price_efhc=payload.price_efhc,
                price_ton=payload.price_ton,
                price_usdt=payload.price_usdt,
                pay_currencies=payload.pay_currencies,
                category=payload.category,
                badge=payload.badge,
                action_mode=payload.action_mode,
                external_url=payload.external_url,
                delivery_mode=payload.delivery_mode,
                sort_order=payload.sort_order,
            ),
        )
    except ValueError as exc:
        code = str(exc)
        if code in SHOP_PRICE_ERROR_CODES:
            raise HTTPException(status_code=422, detail=code) from None
        logger.warning("admin upsert item rejected: %s", code)
        raise HTTPException(status_code=400, detail=code) from None
    except Exception:
        logger.exception("admin upsert item failed")
        raise HTTPException(
            status_code=500,
            detail="ADMIN_ITEM_UPSERT_UNAVAILABLE",
        ) from None


@router.get("/order/{order_id}", response_model=AdminOrderOut)
async def admin_get_order(
    order_id: ApiLifetimeId,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin)],
) -> AdminOrderOut:
    """Прочитать заказ по canonical order ID."""
    try:
        page = await admin_list_orders(
            db, limit=1, order_id=int(order_id), paid_only=True,
        )
        order = next(iter(page["items"]), None)
    except Exception:
        logger.exception("admin order read failed")
        raise HTTPException(
            status_code=500,
            detail="ADMIN_ORDER_READ_UNAVAILABLE",
        ) from None
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return _order_to_out(order)


@router.get(
    "/orders/user/{global_id}",
    response_model=list[AdminOrderOut],
)
async def admin_list_user_orders(
    global_id: ApiExternalGlobalId,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin)],
) -> list[AdminOrderOut]:
    """Список заказов canonical аккаунта по global_id."""
    try:
        page = await admin_list_orders(
            db, global_id=int(global_id), limit=int(limit),
            paid_only=True,
        )
        rows = page["items"]
    except Exception:
        logger.exception("admin user orders failed")
        raise HTTPException(
            status_code=500,
            detail="ADMIN_USER_ORDERS_UNAVAILABLE",
        ) from None
    return [_order_to_out(order) for order in rows]


@router.post("/items/status")
async def admin_set_shop_item_status(
    payload: SetItemStatusIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin_write)],
) -> dict[str, Any]:
    try:
        return cast(
            dict[str, Any],
            await admin_set_item_status(
                db,
                code=payload.code,
                status=payload.status,
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except Exception:
        logger.exception("admin set item status failed")
        raise HTTPException(
            status_code=500,
            detail="ADMIN_ITEM_STATUS_UNAVAILABLE",
        ) from None


# Маршрут совместимости: отдельный редактор цены больше не нужен.
# Канонический Admin Shop Editor использует /items/upsert; этот маршрут
# сохранён для старых операторских интеграций и делегирует тому же
# Shop-хранилищу.
@router.post("/items/set-price")
async def admin_set_item_price(
    payload: SetPriceIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin_write)],
) -> dict[str, Any]:
    """Совместимо обновить цены/валюты карточки по canonical SKU."""
    try:
        return cast(
            dict[str, Any],
            await admin_set_price(
                db,
                code=payload.code,
                price_efhc=payload.price_efhc,
                price_ton=payload.price_ton,
                price_usdt=payload.price_usdt,
                reference_price_efhc=payload.reference_price_efhc,
                reference_price_ton=payload.reference_price_ton,
                reference_price_usdt=payload.reference_price_usdt,
                pay_currencies=payload.pay_currencies,
                is_active=payload.is_active,
                discount_currency=payload.discount_currency,
                discount_percent=payload.discount_percent,
            ),
        )
    except ValueError as exc:
        code = str(exc)
        if code in SHOP_PRICE_ERROR_CODES:
            raise HTTPException(status_code=422, detail=code) from None
        logger.warning("admin set price rejected: %s", code)
        raise HTTPException(status_code=400, detail=code) from None
    except Exception:
        logger.exception("admin set price failed")
        raise HTTPException(
            status_code=500,
            detail="ADMIN_ITEM_PRICE_UNAVAILABLE",
        ) from None


@router.post("/items/delete")
async def admin_delete_shop_item(
    payload: DeleteItemIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin_write)],
) -> dict[str, Any]:
    try:
        return cast(
            dict[str, Any],
            await admin_delete_item(
                db,
                code=payload.code,
            ),
        )
    except ValueError as e:
        raise HTTPException(
            status_code=409,
            detail=f"admin delete item blocked: {e}",
        ) from e
    except Exception:
        logger.exception("admin delete item failed")
        raise HTTPException(
            status_code=500,
            detail="ADMIN_ITEM_DELETE_UNAVAILABLE",
        ) from None
