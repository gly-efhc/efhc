from __future__ import annotations

from typing import Any
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def bind_order_intent_snapshot(db: AsyncSession, *, params: dict[str, Any]) -> None:
    await db.execute(
        text(
            "UPDATE efhc_core.shop_orders "
            "SET memo = :m, "
            "    extra = COALESCE(extra, '{}'::jsonb) || "
            "    jsonb_build_object("
            "      'intent_payload', :m, "
            "      'intent_id', :iid, "
            "      'payment_owner_global_id', :global_id, "
            "      'payment_intent_kind', 'shop_external', "
            "      'payer_wallet_address', COALESCE(extra->>'payer_wallet_address', :payer_wallet_address), "
            "      'delivery_wallet_address', COALESCE(extra->>'delivery_wallet_address', :delivery_wallet_address), "
            "      'vip_number_reserved', :vip_number_reserved"
            "    ), "
            "    updated_at = :updated_at "
            "WHERE id = :oid"
        ),
        params,
    )
