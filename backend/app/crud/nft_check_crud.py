from __future__ import annotations

from typing import Any

from app.core.sql_aliases_core import canon_admin_table
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def check_optional_table(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = :schema
              AND table_name = :table
            LIMIT 1
            """
        ),
        params,
    )


async def read_cached_assets(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            SELECT assets_json 
            FROM efhc_admin.nft_check_cache_ton
            WHERE address = :addr
              AND snapshot_at >= :min_ts
            LIMIT 1
            """
        ),
        params,
    )


async def write_cached_assets(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            INSERT INTO efhc_admin.nft_check_cache_ton (
                address, 
                assets_json,
                snapshot_at
            )
            VALUES (
                :addr,
                CAST(:assets AS jsonb),
                NOW() AT TIME ZONE 'UTC'
            )
            ON CONFLICT (address) DO UPDATE
            SET assets_json = EXCLUDED.assets_json,
                snapshot_at = EXCLUDED.snapshot_at
            """
        ),
        params,
    )


async def read_verified_wallet_address(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                SELECT wallet_address
                  FROM efhc_core.wallet_bindings
                 WHERE global_id = :global_id
                   AND is_active = TRUE
                   AND proof_verified = TRUE
                   AND wallet_address IS NOT NULL
                   AND LENGTH(TRIM(wallet_address)) > 0
                 ORDER BY
                    is_primary DESC,
                    proof_verified_at DESC NULLS LAST,
                    updated_at DESC NULLS LAST,
                    id DESC
                """
        ),
        params,
    )


async def revoke_wallet_admin_nft(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                        UPDATE efhc_admin.admin_nft_whitelist
                           SET is_active = FALSE,
                               revoked_at = COALESCE(revoked_at, NOW()),
                               updated_at = NOW()
                         WHERE ton_wallet_id = :ton_wallet_id
                           AND source = 'env_nft'
                        """
        ),
        params,
    )


async def revoke_other_admin_nft(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                    UPDATE efhc_admin.admin_nft_whitelist
                       SET is_active = FALSE,
                           revoked_at = COALESCE(revoked_at, NOW()),
                           updated_at = NOW()
                     WHERE nft_id = :nft_id
                       AND ton_wallet_id <> :ton_wallet_id
                       AND source = 'env_nft'
                       AND is_active = TRUE
                    """
        ),
        params,
    )


async def upsert_admin_nft(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            
                '\n                    INSERT INTO '
                'efhc_admin.admin_nft_whitelist (\n                    '
                '    ton_wallet_id, nft_id, role, source, is_active,\n '
                '                       note, created_at, updated_at, '
                'revoked_at\n                    ) VALUES (\n          '
                "              :ton_wallet_id, :nft_id, 'admin', "
                "'env_nft', TRUE,\n                        'обнаружено "
                "NFT-проверкой', NOW(), NOW(), NULL\n                  "
                '  )\n                    ON CONFLICT (ton_wallet_id) '
                'DO UPDATE SET\n                        nft_id = '
                'EXCLUDED.nft_id,\n                        role = '
                'EXCLUDED.role,\n                        source = '
                'EXCLUDED.source,\n                        is_active = '
                'TRUE,\n                        note = EXCLUDED.note,\n'
                '                        updated_at = NOW(),\n         '
                '               revoked_at = NULL\n                    '
            
        ),
        params,
    )


async def read_vip_flag(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
        SELECT is_vip
        FROM efhc_core.users
        WHERE global_id = :global_id
        LIMIT 1 
        """
        ),
        params,
    )


async def check_vip_log_table(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = :schema
          AND table_name = :table
        LIMIT 1
        """
        ),
        params,
    )


async def insert_vip_log(
    db: AsyncSession,
    params: dict[str, Any],
    *,
    table: str = "vip_status_log",
):
    table = canon_admin_table(table)
    return await db.execute(
        text(
            f"""
        INSERT INTO efhc_admin.{table} (
            global_id,
            old_flag,
            new_flag,
            created_at
        ) 
        VALUES (
            :global_id,
            :old,
            :new,
            NOW() AT TIME ZONE 'UTC'
        )
        """
        ),
        params,
    )


async def read_stale_vip_owners(db: AsyncSession):
    return await db.execute(
        text(
            """
            SELECT u.global_id
              FROM efhc_core.users AS u
             WHERE u.is_vip = TRUE
               AND NOT EXISTS (
                   SELECT 1
                     FROM efhc_core.wallet_bindings wb
                    WHERE wb.global_id = u.global_id
                      AND wb.is_active = TRUE
                      AND wb.proof_verified = TRUE
                      AND wb.wallet_address IS NOT NULL
                      AND LENGTH(TRIM(wb.wallet_address)) > 0
               )
             ORDER BY u.global_id ASC
            """
        )
    )


async def read_wallet_candidates(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
        SELECT DISTINCT ON (wb.global_id)
            wb.global_id,
            wb.wallet_address AS wallet_address,
            'wallet_bindings' AS wallet_source
        FROM efhc_core.wallet_bindings wb
        WHERE wb.is_active = TRUE
          AND wb.proof_verified = TRUE
          AND wb.wallet_address IS NOT NULL
          AND LENGTH(TRIM(wb.wallet_address)) > 0
        ORDER BY
            wb.global_id ASC,
            wb.is_primary DESC,
            wb.proof_verified_at DESC NULLS LAST,
            wb.updated_at DESC NULLS LAST,
            wb.id DESC
        OFFSET :off
        LIMIT :lim
        """
        ),
        params,
    )


async def count_wallet_owners(db: AsyncSession):
    return await db.execute(
        text(
            """
        SELECT COUNT(DISTINCT wb.global_id)
        FROM efhc_core.wallet_bindings wb
        WHERE wb.is_active = TRUE
          AND wb.proof_verified = TRUE
          AND wb.wallet_address IS NOT NULL
          AND LENGTH(TRIM(wb.wallet_address)) > 0
        """
        )
    )


async def count_vip_users(db: AsyncSession):
    return await db.execute(
        text(
            """
        SELECT COUNT(*)
        FROM efhc_core.users
        WHERE is_vip = TRUE
        """
        )
    )


async def read_collection_observation_ready(db: AsyncSession):
    return await db.execute(
        text("""
        SELECT EXISTS(SELECT 1 FROM efhc_core.app_settings
                      WHERE key='scheduler.vip_collection.observation')
    """)
    )


async def read_collection_vip_assets(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            '\n        SELECT DISTINCT n.nft_address,n.nft_index\n     '
            '     FROM efhc_core.wallet_bindings w\n          JOIN '
            'efhc_core.vip_nft_owners n ON '
            'n.wallet_address=w.wallet_address\n         WHERE '
            'w.global_id=:gid AND w.is_active AND w.proof_verified\n   '
            "        AND n.source='snapshot' AND n.superseded_at IS "
            'NULL\n         ORDER BY n.nft_address\n    '
        ),
        params,
    )


async def read_collection_number_candidates(db: AsyncSession):
    return await db.execute(
        text("""
        SELECT n.nft_address,n.wallet_address,n.tx_lt,n.on_sale
          FROM efhc_core.vip_nft_owners n
         WHERE n.source='snapshot' AND n.superseded_at IS NULL
         ORDER BY n.nft_address
    """)
    )
