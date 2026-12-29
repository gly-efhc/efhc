from __future__ import annotations

from app.core.config_core import get_settings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

SCHEMA = getattr(get_settings(), "DB_SCHEMA_CORE", "efhc_core")


async def read_withdraw_detail(
    db: AsyncSession, *, request_id: int, global_id: int
):
    q = text(
        "\n".join(
            [
                "SELECT",
                "  id,",
                "  amount,",
                "  status,",
                "  idempotency_key AS idempotency_key,",
                "  hold_done,",
                "  refund_done,",
                "  payout_ref,",
                "  created_at,",
                "  updated_at,",
                "  global_id, cancel_requested_at",
                f"FROM {SCHEMA}.withdraw_requests",
                "WHERE id = :rid AND global_id = :global_id",
                "LIMIT 1",
            ]
        )
    )
    params = {
        "rid": int(request_id),
        "global_id": global_id,
    }
    r = await db.execute(q, params)
    row = r.fetchone()
    return row
