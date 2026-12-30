from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def bind_order_intent_snapshot(
    db: AsyncSession, *, params: dict[str, Any]
) -> None:
    await db.execute(
        text(
            
                'UPDATE efhc_core.shop_orders SET memo = CAST(:m AS '
                "text),     extra = COALESCE(extra, '{}'::jsonb) ||    "
                " jsonb_build_object(      'intent_payload', CAST(:m "
                "AS text),       'intent_id', CAST(:iid AS bigint),    "
                "   'payment_owner_global_id', CAST(:global_id AS "
                "text),       'payment_intent_kind', 'shop_external',  "
                "     'payer_wallet_address', "
                "COALESCE(extra->>'payer_wallet_address', "
                'CAST(:payer_wallet_address AS text)),       '
                "'delivery_wallet_address', "
                "COALESCE(extra->>'delivery_wallet_address', "
                'CAST(:delivery_wallet_address AS text)),       '
                "'vip_number_reserved', CAST(:vip_number_reserved AS "
                'text)    ),     updated_at = :updated_at WHERE id = '
                ':oid'
            
        ),
        params,
    )


async def lock_shop_abort_intent(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
        SELECT id, status, payload, idempotency_key, external_tx_hash,
               created_at
          FROM efhc_core.payment_intents
         WHERE id=:iid AND global_id=:owner AND purpose='shop_external'
         FOR UPDATE
    """),
        params,
    )


async def lock_shop_abort_order(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
        SELECT id, status, tx_hash, paid_at, extra
          FROM efhc_core.shop_orders
         WHERE global_id=:owner AND idempotency_key=:key
           AND extra->>'intent_id'=:iid_text AND memo=:memo
         FOR UPDATE
    """),
        params,
    )


async def read_shop_abort_inbox_candidates(
    db: AsyncSession, params: dict[str, Any]
):
    # Restrict the inbox scan to the issued intent's time and exact
    # payload text. The Watcher accepts canonical wrappers plus legacy
    # substring routing; only its parser decides semantic equality.
    return await db.execute(
        text("""
            SELECT DISTINCT memo
              FROM efhc_core.ton_inbox_logs
             WHERE created_at >= date_trunc(
                       'second', CAST(:issued_at AS timestamptz)
                   )
               AND strpos(memo, CAST(:memo AS text)) > 0
        """),
        params,
    )


async def cancel_unpaid_shop_intent(
    db: AsyncSession, params: dict[str, Any]
):
    await db.execute(
        text("""
        UPDATE efhc_core.payment_intents
           SET status='CANCELED', updated_at=NOW()
         WHERE id=:iid AND global_id=:owner AND status='PENDING'
           AND external_tx_hash IS NULL
    """),
        params,
    )
    await db.execute(
        text(
            '\n'
            '        UPDATE efhc_core.shop_orders\n'
            "           SET status='CANCELED', updated_at=NOW(),\n"
            '               extra=extra || jsonb_build_object(\n'
            "                   'wallet_abort', "
            "jsonb_build_object('outcome', CAST(:outcome AS text), "
            "'at', NOW())\n"
            '               )\n'
            '         WHERE id=:oid AND global_id=:owner AND '
            "status='PENDING'\n"
            '           AND tx_hash IS NULL AND paid_at IS NULL\n'
            '    '
        ),
        params,
    )


async def release_exact_shop_vip_reservation(
    db: AsyncSession, params: dict[str, Any]
):
    await db.execute(
        text("""
        UPDATE efhc_core.shop_items
           SET extra=extra-'vip_number_reservation', updated_at=NOW()
         WHERE sku=:sku
           AND extra->'vip_number_reservation'->>'global_id'=:owner_wire
           AND extra->'vip_number_reservation'->>'order_id'=:oid_text
           AND extra->'vip_number_reservation'->>'intent_id'=:iid_text
           AND extra->'vip_number_reservation'->>'idempotency_key'=:key
           AND NOT (extra ? 'vip_number_claim')
    """),
        params,
    )
