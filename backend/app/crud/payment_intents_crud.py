from __future__ import annotations

from typing import Any

from app.domain.finance.shop_payment_window import (
    CONFIRMATION_INTERVAL_SQL,
)
from app.models.shop_models import ShopItem
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

_PI_SEQUENCE_EXPR = "pg_get_serial_sequence(:pi_table, 'id')"


async def count_pending_intents(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                'SELECT count(*) FROM efhc_core.payment_intents WHERE '
                'global_id = :global_id AND purpose = :purpose AND '
                "status = 'PENDING' AND (CASE WHEN purpose = "
                "'shop_external' THEN created_at + "
                f"""{CONFIRMATION_INTERVAL_SQL}"""
                ' ELSE expires_at END) > NOW()'
            
        ),
        params,
    )


async def find_intent_by_idempotency(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                SELECT * FROM efhc_core.payment_intents
                 WHERE global_id = :global_id
                   AND purpose = :purpose
                   AND idempotency_key = :idempotency_key
                 LIMIT 1
                """
        ),
        params,
    )


async def allocate_intent_id(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text("SELECT nextval(" + _PI_SEQUENCE_EXPR + ")"), params
    )


async def insert_payment_intent(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            INSERT INTO efhc_core.payment_intents (
                id, tg_id, global_id, purpose, package_id, asset,
                amount_asset_d8, efhc_amount_d8, status,
                idempotency_key, payload, to_address, external_tx_hash,
                created_at, expires_at, updated_at
            )
            VALUES (
                :id, :tg_id, :global_id, :purpose, :package_id,
                :asset, :amount_asset_d8, :efhc_amount_d8, :status,
                :idempotency_key, :payload, :to_address, NULL,
                :now, :expires_at, :now
            )
            ON CONFLICT (global_id, purpose, idempotency_key)
            DO NOTHING
            RETURNING *
            """
        ),
        params,
    )


async def find_active_deposit_package(
    db: AsyncSession, package_id: int
):
    return await db.execute(
        select(ShopItem)
        .where(ShopItem.id == int(package_id))
        .where(ShopItem.is_active.is_(True))
        .where(ShopItem.quantity_efhc.is_not(None))
        .limit(1)
    )


async def list_recent_intent_ids(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "\n".join(
                [
                    "SELECT id",
                    "  FROM efhc_core.payment_intents",
                    " WHERE global_id = :global_id",
                    " ORDER BY id DESC",
                    " LIMIT :lim",
                ]
            )
        ),
        params,
    )


async def read_intent_status(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            "\n".join(
                [
                    "SELECT id, global_id, purpose, asset,",
                    "       amount_asset_d8::numeric,",
                    "       efhc_amount_d8::numeric,",
                    "       status, payload, to_address,",
                    "       external_tx_hash,",
                    "       created_at, expires_at",
                    "  FROM efhc_core.payment_intents",
                    " WHERE id = :iid AND global_id = :global_id",
                    " LIMIT 1",
                ]
            )
        ),
        params,
    )


async def read_linked_shop_order(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "\n".join(
                [
                    "SELECT id, status, payment_error_log",
                    "  FROM efhc_core.shop_orders",
                    " WHERE global_id = :global_id",
                    "   AND (extra ->> 'intent_id') = :iid",
                    " ORDER BY id DESC",
                    " LIMIT 1",
                ]
            )
        ),
        params,
    )


async def read_intent_inbox(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            "\n".join(
                [
                    "SELECT tx_hash, status, last_error",
                    "  FROM efhc_core.ton_inbox_logs",
                    " WHERE memo = :memo",
                    "    OR tx_hash = :tx_hash",
                    " ORDER BY created_at DESC, id DESC",
                    " LIMIT 1",
                ]
            )
        ),
        params,
    )


async def expire_shop_intents(db: AsyncSession) -> int:
    (
        'Close a bounded batch under the same row lock as payment '
        'settlement.'
    )
    result = await db.execute(
        text(f"""
        WITH due AS (
            SELECT id FROM efhc_core.payment_intents
            WHERE purpose = 'shop_external' AND status = 'PENDING'
              AND created_at <= NOW() - {CONFIRMATION_INTERVAL_SQL}
            ORDER BY created_at, id LIMIT 100 FOR UPDATE SKIP LOCKED
        )
        UPDATE efhc_core.payment_intents AS i
        SET status = 'EXPIRED', updated_at = NOW()
        FROM due WHERE i.id = due.id
        RETURNING i.id
    """)
    )
    return len(result.fetchall())

async def read_pending_shop_submission(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT p.id, p.global_id, p.purpose, p.asset,
                   p.amount_asset_d8, p.payload, p.to_address,
                   p.created_at, o.extra
              FROM efhc_core.payment_intents p
              JOIN efhc_core.shop_orders o
                ON o.global_id = p.global_id
               AND o.idempotency_key = p.idempotency_key
               AND o.memo = p.payload
               AND o.extra->>'intent_id' = CAST(p.id AS text)
             WHERE p.id = :iid AND p.global_id = :global_id
               AND p.purpose = 'shop_external'
               AND p.status = 'PENDING' AND o.status = 'PENDING'
               AND p.created_at + """
            + CONFIRMATION_INTERVAL_SQL
            + """ > NOW()
            """
        ),
        params,
    )


async def read_shop_recovery_batch(
    db: AsyncSession, params: dict[str, Any]
):
    """Rotate bounded unresolved, canonically linked orders."""
    return await db.execute(
        text("""
            WITH eligible AS (
                SELECT p.id, p.created_at, p.expires_at
                  FROM efhc_core.payment_intents p
                  JOIN efhc_core.shop_orders o
                    ON o.global_id = p.global_id
                   AND o.idempotency_key = p.idempotency_key
                   AND o.memo = p.payload
                   AND o.extra->>'intent_id' = CAST(p.id AS text)
                 WHERE p.purpose = 'shop_external'
                   AND p.status IN ('PENDING', 'EXPIRED')
                   AND o.status = 'PENDING'
                   AND p.external_tx_hash IS NULL
                   AND o.tx_hash IS NULL
                   AND p.expires_at > :cutoff
                   AND p.expires_at > p.created_at
            ), pivot AS (
                SELECT id, created_at, expires_at FROM eligible
                ORDER BY id
                LIMIT 1
                OFFSET (
                    SELECT CASE WHEN count(*) = 0 THEN 0 ELSE
                        MOD(GREATEST(
                            CAST(:tick_no AS bigint) - 1, 0
                        ), count(*))
                    END FROM eligible
                )
            ), batch AS (
                SELECT e.id FROM eligible e
                JOIN pivot p ON e.id >= p.id
                 AND e.created_at >= p.created_at
                 AND e.created_at <= p.expires_at
                ORDER BY e.id LIMIT :limit
            )
            SELECT p.id, p.global_id, p.purpose, p.asset,
                   p.amount_asset_d8, p.payload, p.to_address,
                   p.created_at, p.expires_at, o.extra
              FROM batch b
              JOIN efhc_core.payment_intents p ON p.id = b.id
              JOIN efhc_core.shop_orders o
                ON o.global_id = p.global_id
               AND o.idempotency_key = p.idempotency_key
               AND o.memo = p.payload
               AND o.extra->>'intent_id' = CAST(p.id AS text)
             ORDER BY p.id
        """),
        params,
    )


async def read_queued_shop_submission(db: AsyncSession, intent_id: int):
    """Internal queue reference, never used as a public owner selector."""
    return await db.execute(
        text("""
            SELECT p.id,p.global_id,p.purpose,p.asset,p.amount_asset_d8,
                   p.payload,p.to_address,p.created_at,p.expires_at,
                   p.status,o.status AS order_status,o.extra
              FROM efhc_core.payment_intents p
              JOIN efhc_core.shop_orders o
                ON o.global_id=p.global_id
               AND o.idempotency_key=p.idempotency_key
               AND o.memo=p.payload
               AND o.extra->>'intent_id'=CAST(p.id AS text)
             WHERE p.id=:iid AND p.purpose='shop_external'
        """), {"iid": intent_id},
    )
