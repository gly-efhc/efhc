from __future__ import annotations

import sqlalchemy as sa
from app.identity.types import global_id_to_database, parse_global_id
from sqlalchemy.ext.asyncio import AsyncSession


async def read_latest_withdraw(db: AsyncSession, *, global_id: str):
    latest_withdraw = (
        await db.execute(
            sa.text(
                """
                SELECT id, status, global_id
                FROM efhc_core.withdraw_requests
                WHERE global_id = :global_id
                  AND status IN ('PAID', 'REJECTED', 'CANCELED')
                ORDER BY COALESCE(
                    processed_at,
                    updated_at,
                    created_at
                ) DESC, id DESC
                LIMIT 1
                """
            ),
            {
                "global_id": global_id_to_database(
                    parse_global_id(global_id)
                )
            },
        )
    ).first()
    return latest_withdraw
