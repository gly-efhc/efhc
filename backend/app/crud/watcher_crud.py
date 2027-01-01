from __future__ import annotations

from typing import Any

from app.domain.finance.shop_payment_window import (
    CONFIRMATION_INTERVAL_SQL,
    PAYMENT_SECONDS,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Narrow historical cutoff recovery only. This predicate selects
# previously verified atomic Inbox rows for the existing Watcher retry;
# it grants no settlement permission. The canonical 10-day and
# exact time/owner/amount/claim checks still run before any mutation.
_CLOCK_ONLY_SHOP_TAIL = f"""
    CASE WHEN i.status = 'pending_manual'
        AND i.last_error IN (
            'SHOP_CONFIRMATION_WINDOW_EXPIRED', 'INTENT_NOT_PENDING'
        )
    THEN COALESCE(
        i.meta->>'transport_version' = '2'
        AND i.trusted_operation_at > NOW() - INTERVAL '864000 seconds'
        AND i.created_at > NOW() - INTERVAL '864000 seconds'
        AND i.created_at <= NOW()
        AND i.trusted_operation_at <= i.created_at
        AND NOT EXISTS (
            SELECT 1 FROM efhc_core.tx_hash_locks h
             WHERE h.tx_hash = i.tx_hash
        )
        AND EXISTS (
            SELECT 1
              FROM efhc_core.payment_intents p
              JOIN efhc_core.shop_orders o
                ON o.global_id = p.global_id
               AND o.idempotency_key = p.idempotency_key
               AND o.extra->>'intent_id' = CAST(p.id AS text)
               AND o.memo = p.payload
             WHERE p.purpose = 'shop_external'
               AND p.external_tx_hash IS NULL
               AND o.status = 'PENDING'
               AND o.tx_hash IS NULL AND o.paid_at IS NULL
               AND o.extra->>'intent_payload' = p.payload
               AND (
                   i.resolved_global_id IS NULL
                   OR i.resolved_global_id = p.global_id
               )
               AND p.created_at + {CONFIRMATION_INTERVAL_SQL} <= NOW()
               AND (
                   (p.status = 'PENDING' AND i.last_error =
                       'SHOP_CONFIRMATION_WINDOW_EXPIRED')
                   OR (p.status = 'EXPIRED' AND p.updated_at >=
                       p.created_at + {CONFIRMATION_INTERVAL_SQL})
               )
               AND i.memo IN (
                   p.payload,
                   'JETTON_TRANSFER|FORWARD_PAYLOAD=' || p.payload,
                   'JETTON_TRANSFER_NOTIFICATION|FORWARD_PAYLOAD='
                       || p.payload
               )
               AND i.trusted_operation_at >=
                   date_trunc('second', p.created_at)
               AND i.trusted_operation_at < p.expires_at
               AND i.trusted_operation_at < p.created_at +
                   INTERVAL '{PAYMENT_SECONDS} seconds'
        ),
        FALSE
    ) ELSE FALSE END
"""


async def read_inbox_retry_count(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
        SELECT COALESCE(retries_count, 0)
          FROM efhc_core.ton_inbox_logs
         WHERE tx_hash = :tx_hash
        """),
        params,
    )


async def insert_unmatched_incoming(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
        INSERT INTO efhc_core.unmatched_incoming (
            tx_hash, asset, amount_asset_d8,
            from_address, to_address, memo,
            utime, reason, meta, created_at
        ) VALUES (
            :tx, :asset, :amt,
            :fa, :ta, :memo,
            :ut, :reason, CAST(:meta AS JSONB), :now
        )
        ON CONFLICT (tx_hash) DO NOTHING
        """),
        params,
    )


async def upsert_ton_inbox(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            '\n        INSERT INTO efhc_core.ton_inbox_logs\n          '
            '(\n            tx_hash,\n            from_address,\n      '
            '      to_address,\n            amount,\n            '
            'memo,\n            resolved_global_id,\n            '
            'status,\n            retries_count,\n            '
            'last_error,\n            next_retry_at,\n            '
            'processed_at,\n            trusted_operation_at,\n        '
            '    meta,\n            created_at,\n            '
            'updated_at\n          )\n        VALUES\n          (\n    '
            '        :tx_hash,\n            :from_addr,\n            '
            ':to_addr,\n            :amount,\n            :memo,\n     '
            '       :resolved_global_id,\n            CAST(:status AS '
            'VARCHAR),\n            CASE WHEN :is_error THEN 1 ELSE 0 '
            'END,\n            :note,\n            :next_retry_at,\n   '
            '         CASE\n              WHEN CAST(:status AS '
            "VARCHAR) IN (\n                'credited',\n              "
            "  'paid_auto',\n                'paid_pending_manual'\n   "
            '           ) THEN NOW()\n              ELSE NULL\n        '
            '    END,\n            :trusted_operation_at,\n            '
            'CAST(:transport_meta AS jsonb),\n            NOW(),\n     '
            '       NOW()\n          )\n        ON CONFLICT (tx_hash) '
            'DO UPDATE SET\n          status = EXCLUDED.status,\n      '
            '    resolved_global_id = COALESCE(efhc_core.ton_inbox_logs'
            '.resolved_global_id, EXCLUDED.resolved_global_id),\n      '
            '    retries_count = CASE\n            WHEN '
            "EXCLUDED.status LIKE 'error%%'\n            THEN "
            'efhc_core.ton_inbox_logs.retries_count + 1\n            '
            'ELSE efhc_core.ton_inbox_logs.retries_count\n          '
            'END,\n          last_error = EXCLUDED.last_error,\n       '
            '   next_retry_at = EXCLUDED.next_retry_at,\n          '
            'trusted_operation_at = COALESCE(\n            '
            'efhc_core.ton_inbox_logs.trusted_operation_at,\n          '
            '  EXCLUDED.trusted_operation_at\n          ),\n          '
            'meta = COALESCE(efhc_core.ton_inbox_logs.meta, '
            "'{}'::jsonb)\n                 || EXCLUDED.meta,\n        "
            '  updated_at = NOW(),\n          processed_at = CASE\n    '
            '        WHEN EXCLUDED.status IN (\n              '
            "'credited',\n              'paid_auto',\n              "
            "'paid_pending_manual'\n            ) THEN NOW()\n         "
            '   ELSE efhc_core.ton_inbox_logs.processed_at\n          '
            'END\n        WHERE EXCLUDED.resolved_global_id IS NULL\n  '
            '         OR efhc_core.ton_inbox_logs.resolved_global_id '
            'IS NULL\n           OR efhc_core.ton_inbox_logs.resolved_g'
            'lobal_id = EXCLUDED.resolved_global_id\n        RETURNING '
            'created_at, trusted_operation_at\n        '
        ),
        params,
    )


async def read_ton_time_evidence(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "SELECT created_at, trusted_operation_at "
            "FROM efhc_core.ton_inbox_logs "
            "WHERE tx_hash = :h LIMIT 1"
        ),
        params,
    )


async def read_database_time(db: AsyncSession):
    return await db.execute(text("SELECT clock_timestamp()"))


async def read_ton_final_status(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "SELECT status FROM efhc_core.ton_inbox_logs i "
            f"WHERE tx_hash = :h AND NOT ({_CLOCK_ONLY_SHOP_TAIL}) "
            "LIMIT 1"
        ),
        params,
    )


async def read_verified_wallet_owner(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT wb.global_id, wb.tg_id
              FROM efhc_core.wallet_bindings wb
             WHERE wb.wallet_address = :wa
               AND wb.is_active = TRUE
               AND wb.proof_verified = TRUE
               AND wb.global_id IS NOT NULL
             ORDER BY wb.is_primary DESC, wb.id DESC
             LIMIT 1
            """
        ),
        params,
    )


async def read_verified_telegram_owner(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT ui.global_id
              FROM efhc_core.user_identities ui
             WHERE ui.provider = 'telegram'
               AND ui.provider_tenant = 'default'
               AND ui.provider_subject = :subject
               AND ui.status = 'active'
               AND ui.is_verified = TRUE
             LIMIT 1
            """
        ),
        params,
    )


async def read_global_owner(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            SELECT
                u.global_id,
                (
                    SELECT CASE
                        WHEN ui.provider_subject ~ '^[0-9]+$'
                        THEN CAST(ui.provider_subject AS BIGINT)
                        ELSE NULL
                    END
                    FROM efhc_core.user_identities ui
                    WHERE ui.global_id = u.global_id
                      AND ui.provider = 'telegram'
                      AND ui.provider_tenant = 'default'
                      AND ui.status = 'active'
                      AND ui.is_verified = TRUE
                    ORDER BY ui.is_primary DESC, ui.id ASC
                    LIMIT 1
                ) AS telegram_subject
              FROM efhc_core.users u
             WHERE u.global_id = :global_id
             LIMIT 1
            """
        ),
        params,
    )


async def read_legacy_pending_order(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
            SELECT o.id
              FROM efhc_core.shop_orders o
             WHERE o.global_id = :global_id
               AND o.status = 'PENDING'
               AND o.type = :itype
               AND o.quantity_efhc = :q
             ORDER BY o.created_at ASC, o.id ASC
             LIMIT 1
            """),
        params,
    )


async def mark_legacy_order_paid(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
            UPDATE efhc_core.shop_orders
               SET status = 'PAID_AUTO',
                   tx_hash = COALESCE(tx_hash, :h),
                   updated_at = NOW()
             WHERE id = :oid
               AND status = 'PENDING'
            """),
        params,
    )


async def mark_legacy_transport_manual(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            UPDATE efhc_core.ton_inbox_logs
               SET status = :status,
                   last_error = :note,
                   next_retry_at = NULL,
                   updated_at = NOW() AT TIME ZONE 'UTC'
             WHERE tx_hash = :tx_hash
            """
        ),
        params,
    )


async def mark_legacy_transport_retry(
    db: AsyncSession, params: dict[str, Any]
):
    (
        'Keep a transient refetch failure retryable without modifying '
        'payment evidence.'
    )
    return await db.execute(
        text(
            '\n        UPDATE efhc_core.ton_inbox_logs\n           SET '
            'status = :status,\n               last_error = :note,\n   '
            '            retries_count = COALESCE(retries_count, 0) + '
            '1,\n               next_retry_at = :next_retry_at,\n      '
            '         updated_at = NOW()\n         WHERE tx_hash = '
            ":tx_hash\n           AND status NOT IN ('credited', "
            "'paid_auto', 'paid_pending_manual',\n                     "
            "         'pending_manual', 'expired_no_credit')\n        "
        ),
        params,
    )


async def read_retry_candidates(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(f"""
            SELECT tx_hash, from_address, to_address, amount, memo,
                   EXTRACT(EPOCH FROM trusted_operation_at)::bigint
                       AS utime, meta
              FROM efhc_core.ton_inbox_logs i
             WHERE (
                 status NOT IN (:s1, :s2, :s3, :s4, :s5)
                 OR ({_CLOCK_ONLY_SHOP_TAIL})
             )
               AND (next_retry_at IS NULL OR next_retry_at <= NOW())
             ORDER BY COALESCE(updated_at, created_at) ASC
             LIMIT :lim
        """),
        params,
    )


async def read_retry_tx(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            '\n            SELECT tx_hash, from_address, to_address, '
            'amount, memo,\n                   EXTRACT(EPOCH FROM '
            'trusted_operation_at)::bigint AS utime,\n                 '
            '  meta\n              FROM efhc_core.ton_inbox_logs\n     '
            '        WHERE tx_hash = :h\n             LIMIT 1\n        '
        ),
        params,
    )


async def read_historical_ton_hashes(
    db: AsyncSession, aliases: list[str]
):
    (
        'Read existing exact keys; do not claim, canonicalize or '
        'rewrite history.'
    )
    return await db.execute(
        text("""
        SELECT 'claim' AS origin, tx_hash FROM efhc_core.tx_hash_locks
         WHERE tx_hash = ANY(CAST(:aliases AS text[]))
        UNION ALL
        SELECT 'inbox' AS origin, tx_hash FROM efhc_core.ton_inbox_logs
         WHERE tx_hash = ANY(CAST(:aliases AS text[]))
        """),
        {"aliases": aliases},
    )


async def read_accounted_ton_inbox(db: AsyncSession, keys: list[str]):
    (
        'Read existing inbox and global claim together; never mutate '
        'either.'
    )
    return await db.execute(
        text(
            '\n        SELECT i.tx_hash, i.from_address, i.to_address, '
            'i.memo, i.status,\n               i.trusted_operation_at, '
            'i.meta, l.trusted_operation_at AS claim_time,\n           '
            '    l.server_first_seen_at AS claim_first_seen, '
            'l.global_id AS claim_owner\n          FROM '
            'efhc_core.ton_inbox_logs i\n          LEFT JOIN '
            'efhc_core.tx_hash_locks l ON l.tx_hash = i.tx_hash\n      '
            '   WHERE i.tx_hash = ANY(CAST(:keys AS text[]))\n        '
        ),
        {"keys": keys},
    )


async def lock_sdk_watcher_transaction(
    db: AsyncSession, keys: tuple[int, int]
):
    (
        'Serialize the short qualification settlement, not provider '
        'HTTP.'
    )
    return await db.execute(
        text("SELECT pg_advisory_xact_lock(:k1, :k2)"),
        {"k1": keys[0], "k2": keys[1]},
    )


async def read_sdk_withdrawal_evidence(
    db: AsyncSession, aliases: list[str]
):
    (
        'Read canonical withdrawal records, including conflicts; never '
        'mark PAID.'
    )
    return await db.execute(
        text("""
        SELECT id, tx_hash, amount, status, external_address, hold_done,
               refund_done, processed_at
          FROM efhc_core.withdraw_requests
         WHERE tx_hash = ANY(CAST(:aliases AS text[]))
        """),
        {"aliases": aliases},
    )
