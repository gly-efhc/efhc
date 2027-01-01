from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def lock_intent_for_confirmation(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "\n".join(
                [
                    "SELECT * FROM efhc_core.payment_intents",
                    " WHERE id = :iid",
                    "   AND global_id = :global_id",
                    "   AND payload = :p",
                    " FOR UPDATE",
                ]
            )
        ),
        params,
    )


async def read_confirmed_shop_order_status(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "SELECT status FROM efhc_core.shop_orders "
            "WHERE global_id = :global_id "
            "AND ((extra->>'intent_id') = :intent_id "
            "     OR memo = :payload) "
            "ORDER BY id DESC LIMIT 1"
        ),
        params,
    )


async def find_conflicting_intent_tx_hash(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "\n".join(
                [
                    "SELECT id FROM efhc_core.payment_intents",
                    " WHERE external_tx_hash = :h",
                    "   AND id <> :iid",
                    " LIMIT 1",
                ]
            )
        ),
        params,
    )


async def mark_intent_confirmed(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "\n".join(
                [
                    "UPDATE efhc_core.payment_intents",
                    "   SET status = 'CONFIRMED',",
                    "       external_tx_hash = :h,",
                    "       updated_at = :now",
                    " WHERE id = :iid",
                ]
            )
        ),
        params,
    )


async def read_pending_shop_order(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "\n".join(
                [
                    "SELECT o.id AS order_id,",
                    "       o.type AS order_type,",
                    "       o.quantity_efhc AS quantity_efhc,",
                    "       o.idempotency_key AS idempotency_key,",
                    "       o.tx_hash, o.paid_at,",
                    "       o.extra AS extra_json",
                    "  FROM efhc_core.shop_orders o",
                    " WHERE o.global_id = :global_id",
                    "   AND o.memo = :m",
                    "   AND o.status = 'PENDING'",
                    " ORDER BY o.id ASC",
                    " LIMIT 1",
                ]
            )
        ),
        params,
    )


async def set_shop_order_error(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "UPDATE efhc_core.shop_orders "
            "SET payment_error_log = :msg, updated_at = NOW() "
            "WHERE id = :oid"
        ),
        params,
    )


async def lock_vip_number_item(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "SELECT id, extra FROM efhc_core.shop_items "
            "WHERE sku = :sku FOR UPDATE"
        ),
        params,
    )


async def mark_shop_order_paid(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "UPDATE efhc_core.shop_orders "
            "SET status = CASE "
            "WHEN type = 'NFT' THEN 'PAID_PENDING_MANUAL' "
            "ELSE 'PAID_AUTO' END, "
            "tx_hash = :h, "
            "payment_error_log = NULL, "
            "paid_at = COALESCE(paid_at, NOW()), "
            "updated_at = NOW() "
            "WHERE id = :oid "
            "AND status = 'PENDING' "
            "AND tx_hash IS NULL AND paid_at IS NULL "
            "RETURNING type AS order_type, "
            "status AS order_status, "
            "quantity_efhc AS quantity_efhc"
        ),
        params,
    )


async def write_vip_number_claim(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "UPDATE efhc_core.shop_items "
            "SET extra = CAST(:extra AS jsonb), updated_at = :now "
            "WHERE id = :item_id"
        ),
        params,
    )
