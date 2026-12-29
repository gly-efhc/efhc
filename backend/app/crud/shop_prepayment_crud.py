(
    'Persistence-only primitives; caller retains locks and transaction '
    'ownership.'
)

from __future__ import annotations

from typing import Any

from app.domain.finance.shop_payment_window import (
    CONFIRMATION_INTERVAL_SQL,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_LEGACY_LANE = (
    '\n'
    'SELECT EXISTS (\n'
    '    SELECT 1 FROM efhc_core.payment_intents\n'
    "     WHERE global_id=:owner AND purpose='shop_external'\n"
    "       AND status='PENDING' AND created_at + "
    f"""{CONFIRMATION_INTERVAL_SQL}"""
    ' > NOW()\n'
    ')\n'
)
_SELECTED_LANE = (
    '\n'
    'SELECT EXISTS (\n'
    '    SELECT 1 FROM efhc_core.shop_orders\n'
    "     WHERE global_id=:owner AND status='SELECTED'\n"
    "       AND extra ? 'shop_prepayment'\n"
    "       AND created_at + INTERVAL '15 minutes' > NOW()\n"
    '       AND (CAST(:except_key AS text) IS NULL OR idempotency_key '
    '<> :except_key)\n'
    ')\n'
)
_ORDER = (
    '\n'
    'SELECT so.status,so.id,so.extra,pi.id AS linked_intent_id,\n'
    "       CASE WHEN pi.status='PENDING' AND pi.created_at + "
    f"""{CONFIRMATION_INTERVAL_SQL}"""
    ' <= NOW()\n'
    "            THEN 'EXPIRED' ELSE pi.status END AS "
    'linked_intent_status, so.tx_hash,\n'
    "       so.created_at + INTERVAL '15 minutes' > NOW() AS "
    'selection_fresh\n'
    '  FROM efhc_core.shop_orders AS so\n'
    '  LEFT JOIN efhc_core.payment_intents AS pi\n'
    '    ON pi.global_id=so.global_id AND '
    'pi.idempotency_key=so.idempotency_key\n'
    "   AND pi.purpose='shop_external' AND CAST(pi.id AS "
    "text)=so.extra->>'intent_id'\n"
    ' WHERE so.global_id=:owner AND so.idempotency_key=:key\n'
)
_INSERT = (
    '\n'
    'INSERT INTO efhc_core.shop_orders '
    '(global_id,type,status,idempotency_key,extra)\n'
    'VALUES (:owner,:kind,:state,:key,CAST(:extra AS jsonb))\n'
    'ON CONFLICT (global_id,idempotency_key) DO NOTHING\n'
    'RETURNING id\n'
)
_CANCEL = """
UPDATE efhc_core.shop_orders
   SET status='SELECTION_CANCELED', updated_at=NOW()
 WHERE global_id=:owner AND idempotency_key=:key AND status='SELECTED'
   AND extra ? 'shop_prepayment'
RETURNING id
"""

_SELECT_TO_PENDING = (
    '\n'
    'UPDATE efhc_core.shop_orders\n'
    "   SET status='PENDING', expected_amount=:expected_amount,\n"
    '       quantity_efhc=:quantity_efhc, memo=:memo,\n'
    '       extra=extra || CAST(:snapshot AS jsonb), updated_at=NOW()\n'
    ' WHERE id=:order_id AND global_id=:owner AND '
    'idempotency_key=:key\n'
    "   AND status='SELECTED' AND created_at + INTERVAL '15 minutes' > "
    'NOW()\n'
    '   AND expected_amount IS NULL AND quantity_efhc IS NULL\n'
    '   AND memo IS NULL AND tx_hash IS NULL\n'
    "   AND NOT (extra ?| ARRAY['intent_id', 'intent_payload', "
    "'payment_intent_kind'])\n"
    "   AND extra->'shop_prepayment' = CAST(:prepared AS jsonb)\n"
    'RETURNING id\n'
)

_LINK_NEW_INTENT = (
    '\n'
    'UPDATE efhc_core.shop_orders\n'
    '   SET memo=:memo, extra=extra || jsonb_build_object(\n'
    "       'intent_id', CAST(:intent_id AS bigint),\n"
    "       'intent_payload', CAST(:memo AS text),\n"
    "       'payment_owner_global_id', CAST(:owner_wire AS text),\n"
    "       'payment_intent_kind', 'shop_external',\n"
    "       'payer_wallet_address', CAST(:payer_wallet AS text),\n"
    "       'delivery_wallet_address', CAST(:delivery_wallet AS "
    'text),\n'
    "       'vip_number_reserved', CAST(:vip_number AS text)\n"
    '   ), updated_at=NOW()\n'
    ' WHERE id=:order_id AND global_id=:owner AND '
    'idempotency_key=:key\n'
    "   AND status='PENDING' AND tx_hash IS NULL AND "
    'memo=:initial_memo\n'
    "   AND NOT (extra ?| ARRAY['intent_id', 'intent_payload', "
    "'payment_intent_kind'])\n"
    "   AND extra->'shop_prepayment' = CAST(:prepared AS jsonb)\n"
    "   AND extra->>'payment_method' = :method\n"
    "   AND extra->>'external_amount_atomic' = :external_atomic\n"
    "   AND extra->>'to_address' = :receiver\n"
    '   AND EXISTS (\n'
    '       SELECT 1 FROM efhc_core.payment_intents AS i\n'
    '        WHERE i.id=:intent_id AND i.global_id=:owner AND '
    "i.purpose='shop_external'\n"
    "          AND i.idempotency_key=:key AND i.status='PENDING' AND "
    'i.expires_at > NOW()\n'
    '          AND i.asset=:method AND i.to_address=:receiver AND '
    'i.payload=:memo\n'
    '   )\n'
    'RETURNING id\n'
)

_EXISTING_EXTERNAL_INTENT = (
    '\n'
    '            SELECT EXISTS (SELECT 1 FROM '
    'efhc_core.payment_intents\n'
    "               WHERE global_id=:owner AND purpose='shop_external' "
    'AND idempotency_key=:key)\n'
    '            '
)


async def read_selected_lane(db: Any, sql: Any, params: dict[str, Any]):
    return await db.execute(sql(_SELECTED_LANE), params)


async def read_legacy_lane(db: Any, sql: Any, params: dict[str, Any]):
    return await db.execute(sql(_LEGACY_LANE), params)


async def read_preparation_order(
    db: Any, sql: Any, params: dict[str, Any]
):
    return await db.execute(sql(_ORDER), params)


async def cancel_selected_order(
    db: Any, sql: Any, params: dict[str, Any]
):
    return await db.execute(sql(_CANCEL), params)


async def insert_preparation_order(
    db: Any, sql: Any, params: dict[str, Any]
):
    return await db.execute(sql(_INSERT), params)


async def read_existing_external_intent(
    db: Any, sql: Any, params: dict[str, Any]
):
    return await db.execute(sql(_EXISTING_EXTERNAL_INTENT), params)


async def promote_selected_order(
    db: Any, sql: Any, params: dict[str, Any]
):
    return await db.execute(sql(_SELECT_TO_PENDING), params)


async def link_external_intent(
    db: Any, sql: Any, params: dict[str, Any]
):
    return await db.execute(sql(_LINK_NEW_INTENT), params)


async def lock_prepared_vip_order(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            '\n'
            '        SELECT id, status, created_at, expected_amount, '
            'extra,\n'
            "               created_at + INTERVAL '15 minutes' > "
            'clock_timestamp() AS fresh\n'
            '          FROM efhc_core.shop_orders\n'
            '         WHERE global_id=:owner AND idempotency_key=:key '
            'FOR UPDATE\n'
            '    '
        ),
        params,
    )


async def promote_prepared_vip_order(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            '\n'
            '            UPDATE efhc_core.shop_orders\n'
            '               SET status=:paid, expected_amount=:amount, '
            'quantity_efhc=:quantity,\n'
            '                   extra=extra || CAST(:extra AS jsonb), '
            'updated_at=clock_timestamp(),\n'
            '                   paid_at=clock_timestamp()\n'
            '             WHERE id=:id AND global_id=:owner AND '
            "idempotency_key=:key AND status='SELECTED'\n"
            "               AND created_at + INTERVAL '15 minutes' > "
            'clock_timestamp()\n'
            '            RETURNING id\n'
            '        '
        ),
        params,
    )
