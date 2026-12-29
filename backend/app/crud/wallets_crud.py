# backend/app/crud/wallets_crud.py
# ======================================================================
# CRUD для привязанных TON-кошельков (идентификатор для верификации).
# Привязка не является хранением средств.
# ======================================================================

from __future__ import annotations

from typing import Any

from app.identity.types import global_id_to_database, parse_global_id
from app.models.wallets_models import WalletBinding
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession


async def get_wallet_binding(
    db: AsyncSession,
    *,
    global_id: str,
) -> WalletBinding | None:
    """Вернуть привязку кошелька по global_id или None."""

    stmt = select(WalletBinding).where(
        WalletBinding.global_id
        == global_id_to_database(parse_global_id(global_id))
    )
    res = await db.execute(stmt)
    return res.scalar_one_or_none()


async def list_owner_wallets(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                SELECT id,
                       wallet_address,
                       wallet_app,
                       is_primary,
                       is_active,
                       proof_verified,
                       proof_source, proof_verified_at, proof_payload_hash, tg_id,
                       created_at
                  FROM efhc_core.wallet_bindings
                 WHERE global_id = :global_id
                 ORDER BY is_primary DESC, id DESC
                """
        ),
        params,
    )


async def check_project_test_target(db: AsyncSession):
    return await db.execute(
        text("""
        SELECT current_setting('neon.project_id',TRUE)='noisy-lake-52210282'
           AND current_setting('neon.branch_id',TRUE)='br-dawn-hill-bj0y46s0'
           AND current_database()='neondb'
    """)
    )


async def check_project_test_lease(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
        SELECT EXISTS(
          SELECT 1 FROM efhc_core.users u
          JOIN efhc_test.guest_leases l ON l.global_id=u.global_id
          WHERE u.global_id=:gid AND u.is_active
            AND u.meta->>'genesis'='true' AND u.meta->>'test_only'='true'
            AND l.token_hash=:lease_hash AND l.expires_at>now()
            AND NOT EXISTS(SELECT 1 FROM efhc_test.guest_slot_quarantine q WHERE q.global_id=u.global_id)
            AND NOT EXISTS(SELECT 1 FROM efhc_core.user_identities i WHERE i.global_id=u.global_id)
            AND NOT EXISTS(SELECT 1 FROM efhc_admin.admin_whitelist a WHERE a.global_id=u.global_id)
            AND EXISTS(SELECT 1 FROM efhc_core.app_settings WHERE key='genesis.seed.status' AND value='COMPLETE')
        )
    """),
        params,
    )


async def lock_project_wallets(db: AsyncSession):
    return await db.execute(
        text("SELECT pg_advisory_xact_lock(4520045)")
    )


async def lock_owner_test_wallets(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
        SELECT id,wallet_address,is_active,is_primary,proof_source,proof_verified,
               proof_verified_at,proof_payload_hash,tg_id
        FROM efhc_core.wallet_bindings WHERE global_id=:gid ORDER BY id FOR UPDATE
    """),
        params,
    )


async def delete_project_wallet(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
            DELETE FROM efhc_core.wallet_bindings WHERE global_id=:gid AND id=:wid
        """),
        params,
    )


async def clear_project_primary(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
                    UPDATE efhc_core.wallet_bindings SET is_primary=FALSE,updated_at=now()
                    WHERE global_id=:gid AND is_primary
                """),
        params,
    )


async def set_project_primary(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text("""
                    UPDATE efhc_core.wallet_bindings SET is_primary=TRUE,updated_at=now()
                    WHERE global_id=:gid AND id=:wid
                """),
        params,
    )


async def select_project_primary(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
            UPDATE efhc_core.wallet_bindings SET is_primary=(id=:wid),updated_at=now()
            WHERE global_id=:gid
        """),
        params,
    )


async def read_verified_active_wallet(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                SELECT id, wallet_address, wallet_app, is_primary,
                       is_active, proof_verified, created_at
                  FROM efhc_core.wallet_bindings
                 WHERE id = :wallet_id
                   AND global_id = :global_id
                   AND is_active = true
                   AND proof_verified = true
                 LIMIT 1
                """
        ),
        params,
    )


async def has_active_wallet(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            SELECT 1
              FROM efhc_core.wallet_bindings
             WHERE global_id = :global_id
               AND is_active = true
               AND proof_verified = true
             LIMIT 1
            """
        ),
        params,
    )


async def purge_expired_proof_use(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
            DELETE FROM efhc_core.wallet_proof_token_uses
             WHERE proof_payload_hash = :proof_hash
               AND created_at < :cutoff
            """),
        params,
    )


async def read_proof_use(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text("""
                SELECT 1
                  FROM efhc_core.wallet_proof_token_uses
                 WHERE proof_payload_hash = :proof_hash
                   AND created_at >= :cutoff
                 LIMIT 1
                """),
        params,
    )


async def insert_proof_use(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text("""
            INSERT INTO efhc_core.wallet_proof_token_uses
                (global_id, tg_id, wallet_address,
                 proof_payload_hash, idempotency_key, created_at)
            VALUES
                (:global_id, :tg_id, :addr,
                 :proof_hash, :ik, :now)
            ON CONFLICT (proof_payload_hash) DO NOTHING
            RETURNING id
            """),
        params,
    )


async def purge_expired_connect_key(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
            DELETE FROM efhc_core.wallet_connect_idempotency AS idem
             WHERE idem.global_id = :global_id
               AND idem.idempotency_key = :ik
               AND (
                   idem.created_at < :cutoff
                   OR NOT EXISTS (
                       SELECT 1
                         FROM efhc_core.wallet_bindings wb
                        WHERE wb.id = idem.wallet_id
                          AND wb.global_id = idem.global_id
                          AND wb.wallet_address = idem.wallet_address
                          AND wb.is_active = TRUE
                          AND wb.proof_verified = TRUE
                   )
               )
            """),
        params,
    )


async def read_connect_replay(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text("""
                SELECT idem.wallet_id, idem.wallet_address
                  FROM efhc_core.wallet_connect_idempotency AS idem
                  JOIN efhc_core.wallet_bindings AS wb
                    ON wb.id = idem.wallet_id
                   AND wb.global_id = idem.global_id
                   AND wb.wallet_address = idem.wallet_address
                 WHERE idem.global_id = :global_id
                   AND idem.idempotency_key = :ik
                   AND idem.created_at >= :cutoff
                   AND wb.is_active = TRUE
                   AND wb.proof_verified = TRUE
                 LIMIT 1
                """),
        params,
    )


async def read_address_owner(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text("""
                SELECT global_id
                  FROM efhc_core.wallet_bindings
                 WHERE wallet_address = :addr
                 LIMIT 1
                """),
        params,
    )


async def read_owner_binding(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text("""
                SELECT id, is_active
                  FROM efhc_core.wallet_bindings
                 WHERE wallet_address = :addr
                   AND global_id = :global_id
                 LIMIT 1
                """),
        params,
    )


async def reactivate_verified_binding(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
                UPDATE efhc_core.wallet_bindings
                   SET is_active = true,
                       proof_verified = true,
                       proof_verified_at = :now,
                       proof_payload_hash = :proof_hash,
                       proof_source = :proof_source,
                       tg_id = :tg_id,
                       wallet_app = COALESCE(:wallet_app, wallet_app),
                       updated_at = :now
                 WHERE id = :id
                   AND global_id = :global_id
                """),
        params,
    )


async def insert_verified_binding(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
                        INSERT INTO efhc_core.wallet_bindings
                            (global_id, tg_id, wallet_address,
                             wallet_app, is_primary, is_active,
                             proof_verified, proof_verified_at,
                             proof_payload_hash, proof_source,
                             created_at, updated_at)
                        VALUES
                            (:global_id, :tg_id, :addr,
                             :wallet_app, false, true,
                             true, :now, :proof_hash, :proof_source,
                             :now, :now)
                        RETURNING id
                        """),
        params,
    )


async def read_verified_primary(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
                SELECT 1
                  FROM efhc_core.wallet_bindings
                 WHERE global_id = :global_id
                   AND is_primary = true
                   AND is_active = true
                   AND proof_verified = true
                 LIMIT 1
                """),
        params,
    )


async def save_connect_key(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text("""
            INSERT INTO efhc_core.wallet_connect_idempotency
                (global_id, tg_id, idempotency_key,
                 wallet_id, wallet_address, created_at)
            VALUES
                (:global_id, :tg_id, :ik,
                 :wallet_id, :addr, :now)
            ON CONFLICT (global_id, idempotency_key) DO NOTHING
            """),
        params,
    )


async def has_verified_wallet_source(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
            SELECT EXISTS (
                SELECT 1
                FROM efhc_core.wallet_bindings wb
                WHERE wb.global_id = :global_id
                  AND wb.is_active = TRUE
                  AND wb.proof_verified = TRUE
                  AND wb.wallet_address IS NOT NULL
                  AND LENGTH(TRIM(wb.wallet_address)) > 0
            ) AS has_verified_binding
            """),
        params,
    )


async def reset_owner_bindings(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
            UPDATE efhc_core.wallet_bindings
               SET is_active = false,
                   is_primary = false,
                   updated_at = :now
             WHERE global_id = :global_id
               AND (is_active = true OR is_primary = true)
            """),
        params,
    )


async def delete_owner_binding(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
                DELETE FROM efhc_core.wallet_bindings
                 WHERE id = :id
                   AND global_id = :global_id
                RETURNING wallet_address, is_primary
                """),
        params,
    )


async def delete_binding_connect_keys(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
            DELETE FROM efhc_core.wallet_connect_idempotency
             WHERE global_id = :global_id
               AND (wallet_id = :wallet_id OR wallet_address = :wallet_address)
            """),
        params,
    )


async def promote_verified_primary(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
                UPDATE efhc_core.wallet_bindings
                   SET is_primary = TRUE, updated_at = :now
                 WHERE id = (
                     SELECT id
                       FROM efhc_core.wallet_bindings
                      WHERE global_id = :global_id
                        AND is_active = TRUE
                        AND proof_verified = TRUE
                      ORDER BY created_at ASC, id ASC
                      LIMIT 1
                 )
                """),
        params,
    )


async def clear_owner_primary(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text("""
            UPDATE efhc_core.wallet_bindings
               SET is_primary = false,
                   updated_at = :now
             WHERE global_id = :global_id
            """),
        params,
    )


async def set_verified_primary(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text("""
            UPDATE efhc_core.wallet_bindings
               SET is_primary = true,
                   is_active = true,
                   updated_at = :now
             WHERE id = :id
               AND global_id = :global_id
               AND proof_verified = true
            """),
        params,
    )
