# backend/app/crud/shop_crud.py
# ======================================================================
# Назначение кода:
# CRUD для ShopItem. Основной сервис магазина использует
# SQL-оркестрацию, но этот модуль полезен для админки/сидера.
# ======================================================================

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.models.shop_models import ShopItem
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession


async def get_item_by_code(
    db: AsyncSession,
    code: str,
) -> ShopItem | None:
    """Вернуть актив или None по коду товара."""
    stmt = select(ShopItem).where(ShopItem.sku == code)
    res = await db.execute(stmt)
    return res.scalar_one_or_none()


async def list_active_items(
    db: AsyncSession,
    limit: int = 200,
) -> list[ShopItem]:
    """Список активных товаров (is_active=TRUE), лимит сверху."""
    stmt = (
        select(ShopItem)
        .where(ShopItem.is_active.is_(True))
        .order_by(ShopItem.id.asc())
        .limit(limit)
    )
    res = await db.execute(stmt)
    return list(res.scalars().all())


async def lock_selected_vip_number(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                '\n'
                '                    SELECT item.id, item.sku, '
                'item.title, item.description,\n'
                '                           item.quantity_efhc,\n'
                '                           COALESCE(item.is_active, '
                'TRUE) AS is_active, item.extra,\n'
                '                           CASE\n'
                '                   WHEN item.sku ~ '
                "'^EFHC_VIP_NFT_ANY_NUMBER_[0-9]{4}$' THEN EXISTS (\n"
                '                       SELECT 1 FROM '
                'efhc_core.shop_items other_item\n'
                '                        WHERE other_item.sku = '
                "'EFHC_VIP_NFT_NUMBER_' || right(item.sku, 4)\n"
                '                   )\n'
                '                   WHEN item.sku ~ '
                "'^EFHC_VIP_NFT_NUMBER_[0-9]{4}$' THEN EXISTS (\n"
                '                       SELECT 1 FROM '
                'efhc_core.shop_items other_item\n'
                '                        WHERE other_item.sku = '
                "'EFHC_VIP_NFT_ANY_NUMBER_' || right(item.sku, 4)\n"
                '                   )\n'
                '                   ELSE FALSE\n'
                '               END AS alias_collision\n'
                '                      FROM efhc_core.shop_items item\n'
                '                     WHERE item.sku = :sku\n'
                '                     FOR UPDATE OF item\n'
                '                    '
            
        ),
        params,
    )


async def bind_vip_reservation(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                '\n'
                '            UPDATE efhc_core.shop_items\n'
                '               SET extra = CAST(:extra AS jsonb), '
                'updated_at = :updated_at\n'
                '             WHERE id = :item_id\n'
                '            '
            
        ),
        params,
    )


async def claim_vip_number(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            
                '\n'
                '            UPDATE efhc_core.shop_items\n'
                '               SET extra = CAST(:extra AS jsonb), '
                'updated_at = :updated_at\n'
                '             WHERE id = :item_id\n'
                '            '
            
        ),
        params,
    )


async def find_order_by_idempotency(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                '\n'
                '                    SELECT id, global_id, type, '
                'status, quantity_efhc,\n'
                '                           expected_amount, memo, '
                'tx_hash, idempotency_key,\n'
                '                           created_at, extra\n'
                '                      FROM efhc_core.shop_orders\n'
                '                     WHERE global_id = :global_id\n'
                '                       AND idempotency_key = :idk\n'
                '                     LIMIT 1\n'
                '                    '
            
        ),
        params,
    )


async def read_spend_ledger(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                SELECT id, amount, direction, balance_type, reason,
                       idempotency_key, meta, created_at
                  FROM efhc_core.efhc_transfers_log
                 WHERE global_id = :global_id
                   AND idempotency_key IN (:bonus_key, :main_key)
                 ORDER BY id ASC
                """
        ),
        params,
    )


async def hide_legacy_item(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            
                '\n'
                '            UPDATE efhc_core.shop_items\n'
                '               SET is_active = FALSE, extra = '
                'CAST(:extra AS jsonb), updated_at = NOW()\n'
                '             WHERE sku = :sku\n'
                '            '
            
        ),
        params,
    )


async def migrate_package_sku(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            
                '\n'
                '                    UPDATE efhc_core.shop_items\n'
                '                       SET sku = :stable_sku, title = '
                ':title,\n'
                '                           quantity_efhc = '
                ':quantity_efhc,\n'
                '                           extra = CAST(:extra AS '
                'jsonb), updated_at = NOW()\n'
                '                     WHERE sku = :legacy_sku\n'
                '                    '
            
        ),
        params,
    )


async def upsert_fixed_package(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                    INSERT INTO efhc_core.shop_items (
                        sku, title, description, quantity_efhc,
                        is_active, extra, created_at, updated_at
                    ) VALUES (
                        :sku, :title, NULL, :quantity_efhc, FALSE,
                        CAST(:extra AS jsonb), NOW(), NOW()
                    )
                    ON CONFLICT (sku) DO NOTHING
                    RETURNING id
                    """
        ),
        params,
    )


async def upsert_custom_package(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                INSERT INTO efhc_core.shop_items (
                    sku, title, description, quantity_efhc,
                    is_active, extra, created_at, updated_at
                ) VALUES (
                    :sku, :title, :description, NULL, FALSE,
                    CAST(:extra AS jsonb), NOW(), NOW()
                )
                ON CONFLICT (sku) DO NOTHING
                RETURNING id
                """
        ),
        params,
    )


async def migrate_nft_sku(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                    UPDATE efhc_core.shop_items
                       SET sku = :canonical_sku,
                           title = 'EFHC VIP NFT',
                           extra = CAST(:extra AS jsonb),
                           updated_at = :updated_at
                     WHERE id = :item_id
                    """
        ),
        params,
    )


async def upsert_nft_item(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                    INSERT INTO efhc_core.shop_items (
                        sku, title, description, quantity_efhc,
                        is_active, extra, created_at, updated_at
                    ) VALUES (
                        :sku, :title, NULL, NULL, FALSE,
                        CAST(:extra AS jsonb), :created_at, :updated_at
                    )
                    ON CONFLICT (sku) DO NOTHING
                    RETURNING id
                    """
        ),
        params,
    )


async def list_legacy_skus(db: AsyncSession):
    return await db.execute(
        text(
            
                '\n'
                '                SELECT sku FROM efhc_core.shop_items\n'
                "                 WHERE (sku ~ '^EFHC_[0-9]+$'\n"
                "                        OR sku IN ('EFHC_VIP_NFT', "
                "'VIP_NFT_TON', 'VIP_NFT_USDT', 'VIP_NFT_EFHC'))\n"
                '                   AND COALESCE(is_active, TRUE) = '
                'TRUE\n'
                '                '
            
        )
    )


async def read_user_balances(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            SELECT COALESCE(main_balance,0) AS main_balance,
               COALESCE(bonus_balance,0) AS bonus_balance
        FROM efhc_core.users WHERE global_id = :global_id
        LIMIT 1
    """
        ),
        params,
    )


async def read_all_items(db: AsyncSession):
    return await db.execute(
        text(
            """
        SELECT id, sku, title, description, quantity_efhc,
               COALESCE(is_active, TRUE) AS is_active,
               extra
          FROM efhc_core.shop_items
         ORDER BY id ASC
        """
        )
    )


async def read_active_item_by_sku(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                '\n'
                '        SELECT item.id, item.sku, item.title, '
                'item.description, item.quantity_efhc,\n'
                '               COALESCE(item.is_active, TRUE) AS '
                'is_active, item.extra,\n'
                '               CASE\n'
                '                   WHEN item.sku ~ '
                "'^EFHC_VIP_NFT_ANY_NUMBER_[0-9]{4}$' THEN EXISTS (\n"
                '                       SELECT 1 FROM '
                'efhc_core.shop_items other_item\n'
                '                        WHERE other_item.sku = '
                "'EFHC_VIP_NFT_NUMBER_' || right(item.sku, 4)\n"
                '                   )\n'
                '                   WHEN item.sku ~ '
                "'^EFHC_VIP_NFT_NUMBER_[0-9]{4}$' THEN EXISTS (\n"
                '                       SELECT 1 FROM '
                'efhc_core.shop_items other_item\n'
                '                        WHERE other_item.sku = '
                "'EFHC_VIP_NFT_ANY_NUMBER_' || right(item.sku, 4)\n"
                '                   )\n'
                '                   ELSE FALSE\n'
                '               END AS alias_collision\n'
                '          FROM efhc_core.shop_items item\n'
                '         WHERE item.sku = :code AND '
                'COALESCE(item.is_active, TRUE) = TRUE\n'
                '         LIMIT 1\n'
                '        '
            
        ),
        params,
    )


async def insert_external_order(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                '\n'
                '                        INSERT INTO '
                'efhc_core.shop_orders (\n'
                '                            global_id, type, status, '
                'quantity_efhc,\n'
                '                            expected_amount, memo, '
                'idempotency_key, extra,\n'
                '                            created_at, updated_at\n'
                '                        )\n'
                '                        VALUES (\n'
                '                            :global_id, :otype, '
                ':status, :qty,\n'
                '                            :expected_amount, :memo, '
                ':idk, CAST(:extra AS jsonb),\n'
                '                            :created_at, :updated_at\n'
                '                        )\n'
                '                        ON CONFLICT (global_id, '
                'idempotency_key) DO NOTHING\n'
                '                        RETURNING id, global_id, '
                'type, status, quantity_efhc,\n'
                '                                  expected_amount, '
                'memo, tx_hash,\n'
                '                                  idempotency_key, '
                'created_at, extra\n'
                '                        '
            
        ),
        params,
    )


async def insert_efhc_order(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            
                '\n'
                '                            INSERT INTO '
                'efhc_core.shop_orders (\n'
                '                                global_id, type, '
                'status, quantity_efhc,\n'
                '                                expected_amount, '
                'memo, idempotency_key, extra,\n'
                '                                created_at, '
                'updated_at, paid_at\n'
                '                            )\n'
                '                            VALUES (\n'
                '                                :global_id, :otype, '
                ':status, :qty,\n'
                '                                :expected_amount, '
                'NULL, :idk, CAST(:extra AS jsonb),\n'
                '                                NOW(), NOW(), '
                ':paid_at\n'
                '                            )\n'
                '                            ON CONFLICT (global_id, '
                'idempotency_key) DO NOTHING\n'
                '                            RETURNING id, global_id, '
                'type, status,\n'
                '                                      quantity_efhc, '
                'expected_amount, memo,\n'
                '                                      tx_hash, '
                'idempotency_key, created_at, extra\n'
                '                            '
            
        ),
        params,
    )


async def read_admin_items(db: AsyncSession):
    return await db.execute(
        text(
            """
        SELECT id, sku, title, description, quantity_efhc,
               COALESCE(is_active, TRUE) AS is_active,
               extra, created_at, updated_at
          FROM efhc_core.shop_items
         ORDER BY COALESCE((extra->>'sort_order')::int, 100000), id ASC
        """
        )
    )


async def read_admin_item(db: AsyncSession, params: dict[str, Any]):
    statement = """
        SELECT id, sku, title, description, quantity_efhc,
               COALESCE(is_active, TRUE) AS is_active,
               extra, created_at, updated_at
          FROM efhc_core.shop_items
         WHERE sku = :code
         LIMIT 1
    """
    if params.get("for_update"):
        statement += " FOR UPDATE"
    return await db.execute(text(statement), {"code": params["code"]})


async def read_canonical_items(
    db: AsyncSession,
    *,
    skus: list[str],
    for_update: bool = False,
):
    statement = """
        SELECT id, sku, title, description, quantity_efhc,
               COALESCE(is_active, TRUE) AS is_active,
               extra, created_at, updated_at
          FROM efhc_core.shop_items
         WHERE sku = ANY(CAST(:skus AS text[]))
         ORDER BY sku ASC
    """
    if for_update:
        statement += " FOR UPDATE"
    return await db.execute(text(statement), {"skus": skus})


async def write_item_history(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            UPDATE efhc_core.shop_items
               SET extra = CAST(:extra AS jsonb), updated_at = NOW()
             WHERE sku = :code
            """
        ),
        params,
    )


async def upsert_admin_item(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                INSERT INTO efhc_core.shop_items (
                    sku, title, description, quantity_efhc,
                    is_active, extra, created_at, updated_at
                ) VALUES (
                    :sku, :title, :description, :quantity_efhc,
                    :is_active, CAST(:extra AS jsonb), NOW(), NOW()
                )
                ON CONFLICT (sku) DO UPDATE SET
                    title = EXCLUDED.title,
                    description = EXCLUDED.description,
                    quantity_efhc = EXCLUDED.quantity_efhc,
                    is_active = EXCLUDED.is_active,
                    extra = EXCLUDED.extra,
                    updated_at = NOW()
                RETURNING id
                """
        ),
        params,
    )


async def write_item_price(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            UPDATE efhc_core.shop_items
               SET is_active = :active,
                   extra = CAST(:extra AS jsonb),
                   updated_at = NOW()
             WHERE sku = :code
            """
        ),
        params,
    )


async def write_item_status(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            UPDATE efhc_core.shop_items
               SET is_active = :active,
                   extra = CAST(:extra AS jsonb),
                   updated_at = NOW()
             WHERE sku = :code
            """
        ),
        params,
    )


async def count_item_orders(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                    SELECT COUNT(*)
                      FROM efhc_core.shop_orders
                     WHERE COALESCE(extra->>'sku', '') = :code
                    """
        ),
        params,
    )


async def delete_item_by_sku(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            
                'DELETE FROM efhc_core.shop_items WHERE sku = :code '
                'RETURNING id'
            
        ),
        params,
    )


async def count_order_statuses(db: AsyncSession):
    return await db.execute(
        text(
            """
                SELECT status, COUNT(*) AS count
                  FROM efhc_core.shop_orders
                 WHERE status NOT IN ('SELECTED', 'SELECTION_CANCELED')
                 GROUP BY status
                 ORDER BY status
                """
        )
    )


async def count_order_payment_methods(db: AsyncSession):
    return await db.execute(
        text(
            
                '\n'
                "                SELECT COALESCE(extra->>'payment_metho"
                "d', 'UNKNOWN') AS method,\n"
                '                       COUNT(*) AS count\n'
                '                  FROM efhc_core.shop_orders\n'
                "                 WHERE status NOT IN ('SELECTED', "
                "'SELECTION_CANCELED')\n"
                "                 GROUP BY COALESCE(extra->>'payment_me"
                "thod', 'UNKNOWN')\n"
                '                 ORDER BY method\n'
                '                '
            
        )
    )


# Payment truth shared by analytics, paged reads and export.
# External CONFIRMED intents matched exact native transport amounts;
# internal NFT payments must match the immutable owner/split ledger.
_ADMIN_PAID_PROOF = """
    CROSS JOIN LATERAL (
        SELECT i.asset AS asset,
               CASE WHEN matched.exact_payload IS NOT NULL
                    THEN number.payload_atomic * scale.unit
                    WHEN number.inbox_atomic IS NOT NULL
                    THEN number.inbox_atomic * scale.unit
                    ELSE i.amount_asset_d8 END AS amount,
               COALESCE(o.paid_at, l.trusted_operation_at) AS paid_at,
               CASE WHEN matched.exact_payload IS NOT NULL
                         OR number.inbox_atomic IS NOT NULL
                    THEN scale.decimals ELSE 8 END AS precision
          FROM efhc_core.payment_intents i
          JOIN efhc_core.tx_hash_locks l
            ON l.tx_hash=i.external_tx_hash AND l.intent_id=i.id
           AND l.order_id=o.id AND l.global_id=o.global_id
           AND l.purpose=i.purpose
          LEFT JOIN efhc_core.ton_inbox_logs t ON t.tx_hash=l.tx_hash
          CROSS JOIN LATERAL (
              SELECT CASE i.asset WHEN 'TON' THEN 9 ELSE 6 END
                       AS decimals,
                     CASE i.asset WHEN 'TON' THEN 0.000000001::numeric
                                  ELSE 0.000001::numeric END AS unit
          ) scale
          CROSS JOIN LATERAL (
              SELECT regexp_match(
                i.payload,
                '^EFHC2:shop_external:([0-9]{1,20}):' ||
                '(G[0-9]{10}|[0-9]{1,20}):(TON|USDT):([0-9]{1,38})$'
              ) AS exact_payload,
              regexp_match(
                i.payload,
                '^EFHC:shop_external:([0-9]{1,20}):' ||
                '(G[0-9]{10}|[0-9]{1,20})$'
              ) AS legacy_payload,
              CASE WHEN pg_input_is_valid(t.meta::text,'jsonb')
                   THEN t.meta::jsonb ELSE '{}'::jsonb END AS meta
          ) matched
          CROSS JOIN LATERAL (
              SELECT (matched.exact_payload)[4]::numeric
                         AS payload_atomic,
                     CASE WHEN matched.meta->>'transport_version'='2'
                       AND matched.meta->>'financial_asset'=i.asset
                       AND matched.meta->>'token_decimals'=
                           scale.decimals::text
                       AND (
                          (i.asset='TON'
                           AND matched.meta->>'asset'='TON'
                           AND matched.meta->>'native_amount_atomic'=
                               matched.meta->>'amount_atomic')
                          OR (i.asset='USDT'
                              AND matched.meta->>'asset'='JETTON')
                       )
                       AND matched.meta->>'amount_atomic' ~
                           '^[0-9]{1,38}$'
                     THEN (matched.meta->>'amount_atomic')::numeric
                     END AS inbox_atomic
          ) number
         WHERE i.external_tx_hash=o.tx_hash
           AND i.id::text=o.extra->>'intent_id'
           AND i.global_id=o.global_id
           AND i.purpose='shop_external'
           AND i.status='CONFIRMED'
           AND i.asset IN ('TON','USDT')
           AND i.asset=o.extra->>'payment_method'
           AND i.external_tx_hash IS NOT NULL
           AND (
               (
                 (matched.exact_payload)[1]=i.id::text
                 AND ((matched.exact_payload)[2]=
                       'G'||lpad(i.global_id::text,10,'0')
                      OR (matched.exact_payload)[2]=i.tg_id::text)
                 AND (matched.exact_payload)[3]=i.asset
                 AND number.payload_atomic > 0
                 AND (t.tx_hash IS NULL
                      OR number.inbox_atomic=number.payload_atomic)
               )
               OR (
                 (matched.legacy_payload)[1]=i.id::text
                 AND ((matched.legacy_payload)[2]=
                       'G'||lpad(i.global_id::text,10,'0')
                      OR (matched.legacy_payload)[2]=i.tg_id::text)
                 AND i.amount_asset_d8 > 0
                 AND (
                    (number.inbox_atomic > 0
                     AND trunc(number.inbox_atomic*scale.unit,8)=
                         i.amount_asset_d8)
                    OR (number.inbox_atomic IS NULL AND
                        COALESCE(matched.meta->>'transport_version','1')
                           <> '2')
                 )
               )
           )
        UNION ALL
        SELECT 'EFHC'::text AS asset,
               SUM(e.amount)::numeric AS amount,
               COALESCE(o.paid_at, MAX(e.created_at)) AS paid_at,
               8 AS precision
          FROM efhc_core.efhc_transfers_log e
          CROSS JOIN LATERAL (
              SELECT CASE WHEN pg_input_is_valid(e.meta::text,'jsonb')
                          THEN e.meta::jsonb
                          ELSE '{}'::jsonb END AS meta
          ) safe
         WHERE o.type = 'NFT'
           AND o.extra->>'payment_method' = 'EFHC'
           AND o.expected_amount > 0
           AND o.idempotency_key IS NOT NULL
           AND e.global_id = o.global_id
           AND e.idempotency_key IN (
               concat(o.idempotency_key, chr(58), 'bonus'),
               concat(o.idempotency_key, chr(58), 'main')
           )
         HAVING SUM(e.amount) = o.expected_amount
            AND BOOL_AND((
                e.direction = 'debit'
                AND e.reason = CASE WHEN
                    length('mirror:shop:'||(o.extra->>'sku'))<=64
                    THEN 'shop:'||(o.extra->>'sku')
                    ELSE 'shop:purchase' END
                AND safe.meta->>'item_code' = o.extra->>'sku'
                AND safe.meta->>'qty' =
                    COALESCE(o.extra->>'request_quantity','1')
                AND (
                    (e.balance_type = 'bonus' AND e.idempotency_key =
                        concat(o.idempotency_key, chr(58), 'bonus'))
                    OR
                    (e.balance_type = 'main' AND e.idempotency_key =
                        concat(o.idempotency_key, chr(58), 'main'))
                )
            ) IS TRUE)
    ) paid
"""


def nft_issuance_order_condition() -> str:
    """Only the current issuance queue requires live payment proof.

    Historic terminal orders remain readable; their status is not
    rewritten when the original proof is no longer retained.
    """
    return (
        "(o.status <> 'PAID_PENDING_MANUAL' OR EXISTS ("
        "SELECT 1 FROM (SELECT 1) AS payment_anchor "
        + _ADMIN_PAID_PROOF
        + "))"
    )


async def has_nft_order_payment_proof(
    db: AsyncSession, order_id: int
) -> bool:
    """Use canonical paid evidence for the exact locked order."""
    sql = """
        SELECT EXISTS (
            SELECT 1
              FROM efhc_core.shop_orders o
              {proof}
             WHERE o.id = :order_id AND o.type = 'NFT'
        )
    """
    result = await db.execute(
        text(sql.replace("{proof}", _ADMIN_PAID_PROOF)),
        {"order_id": int(order_id)},
    )
    return bool(result.scalar_one())


async def read_confirmed_order_analytics(db: AsyncSession):
    """Single aggregate over the shared proven-paid projection."""
    sql = """
        SELECT COUNT(*)::bigint AS confirmed_count,
               COUNT(*) FILTER (WHERE o.type='EFHC') AS packages_count,
               COUNT(*) FILTER (WHERE o.type='NFT') AS vip_count,
               COUNT(*) FILTER (
                   WHERE o.type='NFT'
                   AND o.status='PAID_PENDING_MANUAL'
               ) AS awaiting_nft_count,
               COALESCE(SUM(paid.amount) FILTER (
                   WHERE paid.asset='TON'),0) AS gram_revenue,
               COUNT(*) FILTER (WHERE paid.asset='TON'
                   AND paid.precision=8) AS gram_legacy_count,
               COALESCE(SUM(paid.amount) FILTER (
                   WHERE paid.asset='USDT'),0) AS usdt_revenue,
               COALESCE(SUM(paid.amount) FILTER (
                   WHERE paid.asset='EFHC'),0) AS internal_efhc
          FROM efhc_core.shop_orders o
          {proof}
         WHERE o.status NOT IN ('SELECTED','SELECTION_CANCELED')
    """
    return await db.execute(text(sql.replace(
        "{proof}", _ADMIN_PAID_PROOF,
    )))


async def read_active_catalog(
    db: AsyncSession,
    *,
    context_skus: list[str] | None = None,
):
    # Canonical context includes the hidden course and VIP price tier.
    # The service decides which unavailable rows may appear in a public
    # view.
    return await db.execute(
        text(
            
                '\n'
                '        SELECT item.id, item.sku, item.title, '
                'item.description,\n'
                '               item.quantity_efhc, '
                'COALESCE(item.is_active, TRUE) AS is_active,\n'
                '               item.extra, item.created_at, '
                'item.updated_at,\n'
                '               CASE\n'
                '                   WHEN item.sku ~ '
                "'^EFHC_VIP_NFT_ANY_NUMBER_[0-9]{4}$' THEN EXISTS (\n"
                '                       SELECT 1 FROM '
                'efhc_core.shop_items other_item\n'
                '                        WHERE other_item.sku = '
                "'EFHC_VIP_NFT_NUMBER_' || right(item.sku, 4)\n"
                '                   )\n'
                '                   WHEN item.sku ~ '
                "'^EFHC_VIP_NFT_NUMBER_[0-9]{4}$' THEN EXISTS (\n"
                '                       SELECT 1 FROM '
                'efhc_core.shop_items other_item\n'
                '                        WHERE other_item.sku = '
                "'EFHC_VIP_NFT_ANY_NUMBER_' || right(item.sku, 4)\n"
                '                   )\n'
                '                   ELSE FALSE\n'
                '               END AS alias_collision\n'
                '          FROM efhc_core.shop_items item\n'
                '         WHERE COALESCE(item.is_active, TRUE) = TRUE\n'
                '            OR item.sku = ANY(CAST(:context_skus AS '
                'text[]))\n'
                '         ORDER BY item.id ASC\n'
                '    '
            
        ),
        {"context_skus": context_skus or []},
    )


async def read_owner_orders(
    db: AsyncSession,
    *,
    global_id: int,
    limit: int,
    after_id: int | None,
    paid_only: bool,
    include_submitted: bool = False,
):
    params: dict[str, Any] = {
        "global_id": int(global_id),
        "lim": limit,
    }
    if after_id is not None:
        params["after_id"] = int(after_id)
    if paid_only and include_submitted:
        # The submitted marker is an untrusted wallet hint for the
        # journal only. The actual order remains PENDING until Watcher.
        cursor = "AND o.id < :after_id " if after_id is not None else ""
        query = text(
            """
            SELECT o.id, o.global_id, o.type, o.status, o.quantity_efhc,
                   o.expected_amount, o.memo, o.tx_hash,
                   o.idempotency_key,
                   o.created_at, o.updated_at, o.paid_at, o.extra
              FROM efhc_core.shop_orders o
             WHERE o.global_id = :global_id
               AND (
                  o.status IN ('PAID_AUTO','PAID_PENDING_MANUAL',
                               'APPROVED','REJECTED',
                               'FULFILLED','ISSUED')
                  OR (o.status = 'PENDING' AND EXISTS (
                      SELECT 1
                        FROM efhc_core.payment_intents p
                       WHERE p.global_id = o.global_id
                         AND p.purpose = 'shop_external'
                         AND (
                             p.status = 'PENDING'
                             OR (
                                 p.status = 'EXPIRED'
                                 AND p.created_at >
                                     NOW() - INTERVAL '10 days'
                                 AND EXISTS (
                                     SELECT 1 FROM
                                         efhc_core.scheduler_task_log l
                                      WHERE l.global_id = p.global_id
                                        AND l.task_name =
                                            'shop_payment_submitted'
                                        AND l.payload->>'intent_id' =
                                            CAST(p.id AS text)
                                 )
                             )
                         )
                         AND p.payload IS NOT NULL
                         AND p.payload = o.memo
                         AND p.idempotency_key = o.idempotency_key
                         AND o.extra->>'intent_id' = CAST(p.id AS text)
                  ))
               )
            """
            + cursor
            + "ORDER BY o.id DESC LIMIT :lim"
        )
    elif paid_only and after_id is not None:
        query = text(
            
                'SELECT id, global_id, type, status, quantity_efhc, '
                'expected_amount, memo, tx_hash, idempotency_key, '
                'created_at, updated_at, paid_at, extra FROM '
                'efhc_core.shop_orders WHERE global_id = :global_id '
                "AND status IN ('PAID_AUTO','PAID_PENDING_MANUAL','APPR"
                "OVED','REJECTED','FULFILLED','ISSUED') AND id < "
                ':after_id ORDER BY id DESC LIMIT :lim'
            
        )
    elif paid_only:
        query = text(
            
                'SELECT id, global_id, type, status, quantity_efhc, '
                'expected_amount, memo, tx_hash, idempotency_key, '
                'created_at, updated_at, paid_at, extra FROM '
                'efhc_core.shop_orders WHERE global_id = :global_id '
                "AND status IN ('PAID_AUTO','PAID_PENDING_MANUAL','APPR"
                "OVED','REJECTED','FULFILLED','ISSUED') ORDER BY id "
                'DESC LIMIT :lim'
            
        )
    elif after_id is not None:
        query = text(
            "SELECT id, global_id, type, status, quantity_efhc, "
            "expected_amount, memo, tx_hash, idempotency_key, "
            "created_at, updated_at, paid_at, extra "
            "FROM efhc_core.shop_orders "
            "WHERE global_id = :global_id "
            "AND status NOT IN ('SELECTED','SELECTION_CANCELED') "
            "AND id < :after_id ORDER BY id DESC LIMIT :lim"
        )
    else:
        query = text(
            "SELECT id, global_id, type, status, quantity_efhc, "
            "expected_amount, memo, tx_hash, idempotency_key, "
            "created_at, updated_at, paid_at, extra "
            "FROM efhc_core.shop_orders "
            "WHERE global_id = :global_id "
            "AND status NOT IN ('SELECTED','SELECTION_CANCELED') "
            "ORDER BY id DESC LIMIT :lim"
        )
    return (await db.execute(query, params)).mappings().all()


async def read_admin_orders(
    db: AsyncSession,
    *,
    limit: int,
    status: str | None,
    item_type: str | None,
    global_id: int | None,
    after_created_at: datetime | None,
    after_id: int | None,
    paid_only: bool = False,
    order_id: int | None = None,
    nft_issuance_view: bool = False,
):
    conds = ["o.status NOT IN ('SELECTED','SELECTION_CANCELED')"]
    params: dict[str, Any] = {}

    if nft_issuance_view:
        conds.append(nft_issuance_order_condition())
    if status:
        conds.append("o.status = :st")
        params["st"] = status
    if global_id is not None:
        conds.append("o.global_id = :global_id")
        params["global_id"] = int(global_id)
    if item_type:
        conds.append("o.type = :itype")
        params["itype"] = item_type
    if after_created_at and after_id is not None:
        conds.append("(o.created_at, o.id) < (:ca, :cid)")
        params["ca"] = after_created_at
        params["cid"] = after_id

    if order_id is not None:
        conds.append("o.id = :order_id")
        params["order_id"] = int(order_id)

    where_clause = " AND ".join(conds)

    sql_tpl = """
            SELECT
          o.id,
          o.global_id,
          u.username,
          o.type,
          o.status,
          o.memo,
          o.tx_hash,
          o.payment_error_log,
          o.created_at,
          o.extra,
          o.quantity_efhc,
          o.expected_amount,
          {paid_at},
          o.fulfilled_at,
          o.updated_at,
          o.idempotency_key,
          {paid_asset},
          {paid_amount},
          {paid_precision}
        FROM efhc_core.shop_orders o
        LEFT JOIN efhc_core.users u ON u.global_id = o.global_id
        {proof}
        WHERE {where_clause}
        ORDER BY o.created_at DESC, o.id DESC
        LIMIT :lim
        """
    q = text(sql_tpl.replace("{where_clause}", where_clause)
        .replace("{proof}", _ADMIN_PAID_PROOF if paid_only else "")
        .replace("{paid_at}",
                 "paid.paid_at" if paid_only else "o.paid_at")
        .replace("{paid_asset}", "paid.asset" if paid_only else "NULL")
        .replace("{paid_amount}",
                 "paid.amount" if paid_only else "NULL")
        .replace("{paid_precision}",
                 "paid.precision" if paid_only else "NULL")
    )
    params["lim"] = limit + 1
    # +1: определить наличие next_cursor

    rs = await db.execute(q, params)
    return rs.fetchall()
