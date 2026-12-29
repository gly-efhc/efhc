from __future__ import annotations

from app.domain.finance.shop_payment_window import (
    CONFIRMATION_INTERVAL_SQL,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def read_active_shop_intent(db: AsyncSession, *, global_id: int):
    row = (
        (
            await db.execute(
                text(
                    "\n".join(
                        [
                            "SELECT pi.id, pi.purpose, pi.asset,",
                            "       pi.amount_asset_d8::numeric,",
                            "       pi.efhc_amount_d8::numeric,",
                            "       pi.status, pi.payload,",
                            "       pi.to_address, pi.created_at,",
                            "       pi.expires_at,",
                            "       so.id AS order_id,",
                            "       so.status AS order_status",
                            "  FROM efhc_core.payment_intents pi",
                            "  LEFT JOIN efhc_core.shop_orders so",
                            "    ON (so.extra ->> 'intent_id') =",
                            "       CAST(pi.id AS text)",
                            " WHERE pi.global_id = :global_id",
                            "   AND pi.purpose = 'shop_external'",
                            "   AND pi.status = 'PENDING'",
                            (
                                '   AND pi.created_at + '
                                f"""{CONFIRMATION_INTERVAL_SQL}"""
                                ' > NOW()'
                            ),
                            " ORDER BY pi.created_at DESC, pi.id DESC",
                            " LIMIT 1",
                        ]
                    )
                ),
                {
                    "global_id": global_id,
                },
            )
        )
        .mappings()
        .first()
    )
    return row


async def read_active_owner(db: AsyncSession, *, global_id: int):
    active = (
        await db.execute(
            text(
                """
                SELECT 1
                  FROM efhc_core.users
                 WHERE global_id = :global_id
                   AND is_active IS TRUE
                 LIMIT 1
                """
            ),
            {"global_id": global_id},
        )
    ).scalar_one_or_none()
    return active
