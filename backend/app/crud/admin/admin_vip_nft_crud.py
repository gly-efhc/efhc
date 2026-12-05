from __future__ import annotations

from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text


async def count_nft_orders_by_status(
    db: AsyncSession, *, global_id: int | None = None,
):
    return await db.execute(text(
            """
            SELECT status, COUNT(*) AS cnt
              FROM efhc_core.shop_orders
             WHERE type = 'NFT'
               AND (CAST(:global_id AS BIGINT) IS NULL OR global_id = :global_id)
             GROUP BY status
            """
        ), {"global_id": global_id})


async def lock_nft_order(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
                """
                SELECT id, global_id, type, status, tx_hash, extra
                  FROM efhc_core.shop_orders
                 WHERE id = :order_id
                 FOR UPDATE
                """
            ), params)


async def write_nft_order_decision(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
            """
            UPDATE efhc_core.shop_orders
               SET status = :status,
                   extra = CAST(:extra AS jsonb),
                   fulfilled_at = CASE
                       WHEN :status = 'APPROVED'
                       THEN COALESCE(fulfilled_at, NOW())
                       ELSE fulfilled_at
                   END,
                   updated_at = NOW()
             WHERE id = :order_id
            """
        ), params)


async def write_issued_number_correction(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
        """
        UPDATE efhc_core.shop_orders
           SET extra = CAST(:extra AS jsonb), updated_at = NOW()
         WHERE id = :order_id
        """
    ), params)
