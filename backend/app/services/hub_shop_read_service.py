from __future__ import annotations

from typing import cast

from app.crud.hub_shop_read_crud import (
    read_active_owner,
    read_active_shop_intent,
)
from app.identity.types import global_id_to_database, parse_global_id
from app.schemas.hub_schemas import BrowserShopActiveIntentOut
from app.services.payment_intents_service import (
    get_intent_status_for_user,
)
from sqlalchemy.ext.asyncio import AsyncSession


def _global_id_db(global_id: str) -> int:
    return cast(int, global_id_to_database(parse_global_id(global_id)))


async def get_active_intent_truth(
    *,
    db,
    global_id: str,
) -> BrowserShopActiveIntentOut | None:
    row = await read_active_shop_intent(
        db, global_id=_global_id_db(global_id)
    )
    if not row:
        return None
    order_id = row.get("order_id")
    flow_row = await get_intent_status_for_user(
        db,
        global_id=global_id,
        intent_id=int(row["id"]),
    )
    flow_truth = (
        flow_row.get("flow_truth") if flow_row.get("ok") else None
    )
    return BrowserShopActiveIntentOut(
        intent_id=int(row["id"]),
        purpose=str(row["purpose"]),
        asset=str(row["asset"]),
        amount_asset_d8=str(row["amount_asset_d8"]),
        external_amount_atomic=flow_row.get("external_amount_atomic"),
        external_decimals=flow_row.get("external_decimals"),
        external_amount_display=flow_row.get("external_amount_display"),
        efhc_amount_d8=(
            str(row["efhc_amount_d8"])
            if row["efhc_amount_d8"] is not None
            else None
        ),
        status=str(row["status"]),
        payload=str(row["payload"]),
        to_address=str(row["to_address"]),
        order_id=int(order_id) if order_id is not None else None,
        order_status=(
            str(row["order_status"])
            if row.get("order_status") is not None
            else None
        ),
        created_at=row["created_at"],
        expires_at=row["expires_at"],
        flow_truth=flow_truth,
    )


async def is_active_handoff_owner(
    db: AsyncSession, *, global_id: int
) -> bool:
    return (
        await read_active_owner(db, global_id=global_id)
    ) is not None
