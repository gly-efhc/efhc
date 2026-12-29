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


async def read_confirmed_order_analytics(db: AsyncSession):
    (
        "Same-owner immutable payment evidence, not an order's quoted "
        'price.'
    )
    return await db.execute(
        text(
            '\n'
            '        WITH candidate_orders AS (\n'
            '            SELECT id, global_id, type, status, '
            'expected_amount, tx_hash,\n'
            '                   idempotency_key, extra\n'
            '              FROM efhc_core.shop_orders\n'
            '             WHERE status IN '
            "('PAID_AUTO','PAID_PENDING_MANUAL','APPROVED','FULFILLED')"
            '\n'
            '        ), external_paid AS (\n'
            '            SELECT o.id, o.type, o.status, i.asset AS '
            'asset,\n'
            '                   i.amount_asset_d8::numeric AS amount\n'
            '              FROM candidate_orders o\n'
            '              JOIN efhc_core.payment_intents i\n'
            "                ON i.id::text = o.extra->>'intent_id'\n"
            '               AND i.global_id = o.global_id\n'
            '               AND i.external_tx_hash = o.tx_hash\n'
            "             WHERE i.purpose = 'shop_external'\n"
            "               AND i.status = 'CONFIRMED'\n"
            "               AND i.asset IN ('TON','USDT')\n"
            "               AND i.asset = o.extra->>'payment_method'\n"
            '               AND i.external_tx_hash IS NOT NULL\n'
            '               AND i.amount_asset_d8 > 0\n'
            '        ), internal_paid AS (\n'
            "            SELECT o.id, o.type, o.status, 'EFHC'::text "
            'AS asset,\n'
            '                   SUM(e.amount)::numeric AS amount\n'
            '              FROM candidate_orders o\n'
            '              JOIN efhc_core.efhc_transfers_log e\n'
            '                ON e.global_id = o.global_id\n'
            '               AND e.idempotency_key IN '
            '(concat(o.idempotency_key, chr(58), '
            "'bonus'),concat(o.idempotency_key, chr(58), 'main'))\n"
            "             WHERE o.type = 'NFT'\n"
            "               AND o.extra->>'payment_method' = 'EFHC'\n"
            '               AND o.expected_amount > 0\n'
            '               AND o.idempotency_key IS NOT NULL\n'
            '             GROUP BY o.id, o.type, o.status, '
            'o.expected_amount, o.idempotency_key,\n'
            "                      o.extra->>'sku', "
            "o.extra->>'request_quantity'\n"
            '            HAVING SUM(e.amount) = o.expected_amount\n'
            '               AND BOOL_AND(\n'
            "                   e.direction = 'debit'\n"
            '                   AND e.reason = '
            "'shop:'||(o.extra->>'sku')\n"
            "                   AND e.meta::jsonb->>'item_code' = "
            "o.extra->>'sku'\n"
            "                   AND e.meta::jsonb->>'qty' = "
            "COALESCE(o.extra->>'request_quantity','1')\n"
            '                   AND (\n'
            "                       (e.balance_type = 'bonus' AND "
            'e.idempotency_key = concat(o.idempotency_key, chr(58), '
            "'bonus'))\n"
            "                       OR (e.balance_type = 'main' AND "
            'e.idempotency_key = concat(o.idempotency_key, chr(58), '
            "'main'))\n"
            '                   )\n'
            '               ) IS TRUE\n'
            '        ), paid AS (\n'
            '            SELECT * FROM external_paid\n'
            '            UNION ALL SELECT * FROM internal_paid\n'
            '        )\n'
            '        SELECT COUNT(*)::bigint AS confirmed_count,\n'
            '               COUNT(*) FILTER (WHERE type = '
            "'EFHC')::bigint AS packages_count,\n"
            '               COUNT(*) FILTER (WHERE type = '
            "'NFT')::bigint AS vip_count,\n"
            "               COUNT(*) FILTER (WHERE type = 'NFT' AND "
            "status = 'PAID_PENDING_MANUAL')::bigint AS "
            'awaiting_nft_count,\n'
            '               COALESCE(SUM(amount) FILTER (WHERE asset = '
            "'TON'),0) AS gram_revenue,\n"
            '               COALESCE(SUM(amount) FILTER (WHERE asset = '
            "'USDT'),0) AS usdt_revenue,\n"
            '               COALESCE(SUM(amount) FILTER (WHERE asset = '
            "'EFHC'),0) AS internal_efhc\n"
            '          FROM paid\n'
            '    '
        )
    )


async def lock_order_for_fulfillment(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT id, global_id, type, status, quantity_efhc,
                   tx_hash, extra
              FROM efhc_core.shop_orders
             WHERE id = :oid
             FOR UPDATE
            """
        ),
        params,
    )


async def read_settlement_timestamps(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "SELECT trusted_operation_at, server_first_seen_at "
            "FROM efhc_core.tx_hash_locks "
            "WHERE tx_hash = :tx_hash AND order_id = :order_id LIMIT 1"
        ),
        params,
    )


async def write_order_fulfillment_error(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                'UPDATE efhc_core.shop_orders SET status = :status, '
                'payment_error_log = :message, fulfilled_at = '
                'COALESCE(fulfilled_at, NOW()), updated_at = NOW() '
                'WHERE id = :oid'
            
        ),
        params,
    )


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
):
    params: dict[str, Any] = {
        "global_id": int(global_id),
        "lim": limit,
    }
    if after_id is not None:
        params["after_id"] = int(after_id)
    if paid_only and after_id is not None:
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
):
    conds = ["o.status NOT IN ('SELECTED','SELECTION_CANCELED')"]
    params: dict[str, Any] = {}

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
          o.paid_at,
          o.fulfilled_at,
          o.updated_at,
          o.idempotency_key
        FROM efhc_core.shop_orders o
        LEFT JOIN efhc_core.users u ON u.global_id = o.global_id
        WHERE {where_clause}
        ORDER BY o.created_at DESC, o.id DESC
        LIMIT :lim
        """
    q = text(sql_tpl.replace("{where_clause}", where_clause))
    params["lim"] = limit + 1
    # +1: определить наличие next_cursor

    rs = await db.execute(q, params)
    return rs.fetchall()
