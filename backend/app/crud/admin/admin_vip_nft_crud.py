from __future__ import annotations

from typing import Any

from app.crud import shop_crud
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def count_nft_orders_by_status(
    db: AsyncSession,
    *,
    global_id: int | None = None,
):
    sql = """
        SELECT o.status, COUNT(*) AS cnt
          FROM efhc_core.shop_orders o
         WHERE o.type = 'NFT'
           AND (CAST(:global_id AS BIGINT) IS NULL
                OR o.global_id = :global_id)
           AND {eligible}
         GROUP BY o.status
    """
    return await db.execute(
        text(sql.replace(
            "{eligible}", shop_crud.nft_issuance_order_condition()
        )),
        {"global_id": global_id},
    )


async def has_nft_order_payment_proof(
    db: AsyncSession, order_id: int
) -> bool:
    return await shop_crud.has_nft_order_payment_proof(db, order_id)



async def read_nft_order(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text('SELECT id, global_id, type, status, tx_hash, extra '
             'FROM efhc_core.shop_orders WHERE id = :order_id'),
        params,
    )


async def lock_nft_order(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                SELECT id, global_id, type, status, tx_hash, extra
                  FROM efhc_core.shop_orders
                 WHERE id = :order_id
                 FOR UPDATE
                """
        ),
        params,
    )


async def write_nft_order_decision(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            UPDATE efhc_core.shop_orders
               SET status = CAST(:status AS VARCHAR(24)),
                   extra = CAST(:extra AS jsonb),
                   fulfilled_at = CASE
                       WHEN CAST(:status AS VARCHAR(24)) = 'APPROVED'
                       THEN COALESCE(fulfilled_at, NOW())
                       ELSE fulfilled_at
                   END,
                   updated_at = NOW()
             WHERE id = :order_id
            """
        ),
        params,
    )
