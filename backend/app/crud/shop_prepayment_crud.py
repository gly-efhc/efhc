"""Persistence-only primitives; caller retains locks and transaction ownership."""
from __future__ import annotations

from typing import Any

from app.domain.finance.shop_payment_window import (
    CONFIRMATION_INTERVAL_SQL,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_LEGACY_LANE = f"""
SELECT EXISTS (
    SELECT 1 FROM efhc_core.payment_intents
     WHERE global_id=:owner AND purpose='shop_external'
       AND status='PENDING' AND created_at + {CONFIRMATION_INTERVAL_SQL} > NOW()
)
"""
_SELECTED_LANE = """
SELECT EXISTS (
    SELECT 1 FROM efhc_core.shop_orders
     WHERE global_id=:owner AND status='SELECTED'
       AND extra ? 'shop_prepayment'
       AND created_at + INTERVAL '15 minutes' > NOW()
       AND (CAST(:except_key AS text) IS NULL OR idempotency_key <> :except_key)
)
"""
_ORDER = f"""
SELECT so.status,so.id,so.extra,pi.id AS linked_intent_id,
       CASE WHEN pi.status='PENDING' AND pi.created_at + {CONFIRMATION_INTERVAL_SQL} <= NOW()
            THEN 'EXPIRED' ELSE pi.status END AS linked_intent_status, so.tx_hash,
       so.created_at + INTERVAL '15 minutes' > NOW() AS selection_fresh
  FROM efhc_core.shop_orders AS so
  LEFT JOIN efhc_core.payment_intents AS pi
    ON pi.global_id=so.global_id AND pi.idempotency_key=so.idempotency_key
   AND pi.purpose='shop_external' AND CAST(pi.id AS text)=so.extra->>'intent_id'
 WHERE so.global_id=:owner AND so.idempotency_key=:key
"""
_INSERT = """
INSERT INTO efhc_core.shop_orders (global_id,type,status,idempotency_key,extra)
VALUES (:owner,:kind,:state,:key,CAST(:extra AS jsonb))
ON CONFLICT (global_id,idempotency_key) DO NOTHING
RETURNING id
"""
_CANCEL = """
UPDATE efhc_core.shop_orders
   SET status='SELECTION_CANCELED', updated_at=NOW()
 WHERE global_id=:owner AND idempotency_key=:key AND status='SELECTED'
   AND extra ? 'shop_prepayment'
RETURNING id
"""

_SELECT_TO_PENDING = """
UPDATE efhc_core.shop_orders
   SET status='PENDING', expected_amount=:expected_amount,
       quantity_efhc=:quantity_efhc, memo=:memo,
       extra=extra || CAST(:snapshot AS jsonb), updated_at=NOW()
 WHERE id=:order_id AND global_id=:owner AND idempotency_key=:key
   AND status='SELECTED' AND created_at + INTERVAL '15 minutes' > NOW()
   AND expected_amount IS NULL AND quantity_efhc IS NULL
   AND memo IS NULL AND tx_hash IS NULL
   AND NOT (extra ?| ARRAY['intent_id', 'intent_payload', 'payment_intent_kind'])
   AND extra->'shop_prepayment' = CAST(:prepared AS jsonb)
RETURNING id
"""

_LINK_NEW_INTENT = """
UPDATE efhc_core.shop_orders
   SET memo=:memo, extra=extra || jsonb_build_object(
       'intent_id', CAST(:intent_id AS bigint),
       'intent_payload', CAST(:memo AS text),
       'payment_owner_global_id', CAST(:owner_wire AS text),
       'payment_intent_kind', 'shop_external',
       'payer_wallet_address', CAST(:payer_wallet AS text),
       'delivery_wallet_address', CAST(:delivery_wallet AS text),
       'vip_number_reserved', CAST(:vip_number AS text)
   ), updated_at=NOW()
 WHERE id=:order_id AND global_id=:owner AND idempotency_key=:key
   AND status='PENDING' AND tx_hash IS NULL AND memo=:initial_memo
   AND NOT (extra ?| ARRAY['intent_id', 'intent_payload', 'payment_intent_kind'])
   AND extra->'shop_prepayment' = CAST(:prepared AS jsonb)
   AND extra->>'payment_method' = :method
   AND extra->>'external_amount_atomic' = :external_atomic
   AND extra->>'to_address' = :receiver
   AND EXISTS (
       SELECT 1 FROM efhc_core.payment_intents AS i
        WHERE i.id=:intent_id AND i.global_id=:owner AND i.purpose='shop_external'
          AND i.idempotency_key=:key AND i.status='PENDING' AND i.expires_at > NOW()
          AND i.asset=:method AND i.to_address=:receiver AND i.payload=:memo
   )
RETURNING id
"""

_EXISTING_EXTERNAL_INTENT = """
            SELECT EXISTS (SELECT 1 FROM efhc_core.payment_intents
               WHERE global_id=:owner AND purpose='shop_external' AND idempotency_key=:key)
            """


async def read_selected_lane(db: Any, sql: Any, params: dict[str, Any]):
    return await db.execute(sql(_SELECTED_LANE), params)


async def read_legacy_lane(db: Any, sql: Any, params: dict[str, Any]):
    return await db.execute(sql(_LEGACY_LANE), params)


async def read_preparation_order(db: Any, sql: Any, params: dict[str, Any]):
    return await db.execute(sql(_ORDER), params)


async def cancel_selected_order(db: Any, sql: Any, params: dict[str, Any]):
    return await db.execute(sql(_CANCEL), params)


async def insert_preparation_order(db: Any, sql: Any, params: dict[str, Any]):
    return await db.execute(sql(_INSERT), params)


async def read_existing_external_intent(db: Any, sql: Any, params: dict[str, Any]):
    return await db.execute(sql(_EXISTING_EXTERNAL_INTENT), params)


async def promote_selected_order(db: Any, sql: Any, params: dict[str, Any]):
    return await db.execute(sql(_SELECT_TO_PENDING), params)


async def link_external_intent(db: Any, sql: Any, params: dict[str, Any]):
    return await db.execute(sql(_LINK_NEW_INTENT), params)




async def lock_prepared_vip_order(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text("""
        SELECT id, status, created_at, expected_amount, extra,
               created_at + INTERVAL '15 minutes' > clock_timestamp() AS fresh
          FROM efhc_core.shop_orders
         WHERE global_id=:owner AND idempotency_key=:key FOR UPDATE
    """), params)


async def promote_prepared_vip_order(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text("""
            UPDATE efhc_core.shop_orders
               SET status=:paid, expected_amount=:amount, quantity_efhc=:quantity,
                   extra=extra || CAST(:extra AS jsonb), updated_at=clock_timestamp(),
                   paid_at=clock_timestamp()
             WHERE id=:id AND global_id=:owner AND idempotency_key=:key AND status='SELECTED'
               AND created_at + INTERVAL '15 minutes' > clock_timestamp()
            RETURNING id
        """), params)
