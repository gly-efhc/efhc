from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def read_bank_user_transfers(db: AsyncSession, params: dict[str, Any], *, SCHEMA_CORE: str, where_clause: str, order: str):
    return await db.execute(text("""
            SELECT id, tg_id, global_id, system_entity, amount, direction, reason,
                   created_at, meta
              FROM efhc_core.efhc_transfers_log
             WHERE {where_clause}
             ORDER BY id {order}
             LIMIT :limit OFFSET :offset
            """.replace("efhc_core", SCHEMA_CORE).replace("{where_clause}", where_clause).replace("{order}", order)), params)


async def lock_transfer_for_rollback(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
                """
                SELECT id, global_id, system_entity, amount, direction,
                       balance_type, reason, idempotency_key, meta
                  FROM efhc_core.efhc_transfers_log
                 WHERE id = :txid
                 FOR UPDATE
                """
            ), params)


async def read_rollback_transfer(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
                """
                SELECT id, amount, direction, balance_type, idempotency_key, meta
                  FROM efhc_core.efhc_transfers_log
                 WHERE global_id = :global_id
                   AND system_entity IS NULL
                   AND (
                       idempotency_key = :compensation_idk
                       OR meta LIKE :rollback_marker
                       OR meta LIKE :legacy_marker
                   )
                 ORDER BY id ASC
                 LIMIT 1
                """
            ), params)
