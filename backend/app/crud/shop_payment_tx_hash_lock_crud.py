from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def insert_settlement_claim(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
        INSERT INTO efhc_core.tx_hash_locks (
            tx_hash, purpose, intent_id, order_id, global_id,
            trusted_operation_at, server_first_seen_at, created_at
        ) VALUES (
            :tx_hash, :purpose, :intent_id, :order_id, :global_id,
            :trusted_operation_at, :server_first_seen_at, :created_at
        )
        ON CONFLICT (tx_hash) DO NOTHING
        """
        ),
        params,
    )


async def read_settlement_claim(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                    SELECT purpose, intent_id, order_id, global_id,
                           trusted_operation_at, server_first_seen_at
                      FROM efhc_core.tx_hash_locks
                     WHERE tx_hash = :tx_hash
                    """
        ),
        params,
    )
