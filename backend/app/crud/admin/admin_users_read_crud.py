from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Result
from sqlalchemy.ext.asyncio import AsyncSession


async def search_rows(db: AsyncSession, *, q: str, limit: int):
    prefix = q.strip()
    is_empty = prefix == ""

    sql = text("""
        SELECT
            u.global_id,
            u.username,
            COALESCE(u.is_active, TRUE) AS is_active,
            COALESCE(u.is_vip, FALSE) AS is_vip,
            wallet.wallet_address AS ton_wallet,
            COALESCE(u.main_balance, 0) AS main_balance,
            COALESCE(u.bonus_balance, 0) AS bonus_balance,
            COALESCE(u.available_kwh, 0) AS available_kwh,
            COALESCE(u.total_generated_kwh, 0) AS total_generated_kwh,
            COALESCE(panel_stats.active_panels_count, 0) AS active_panels_count,
            u.last_seen_at
        FROM efhc_core.users u
        LEFT JOIN LATERAL (
            SELECT wb.wallet_address
            FROM efhc_core.wallet_bindings wb
            WHERE wb.global_id = u.global_id
              AND wb.is_active = TRUE
              AND wb.proof_verified = TRUE
            ORDER BY wb.is_primary DESC, wb.id ASC
            LIMIT 1
        ) wallet ON TRUE
        LEFT JOIN LATERAL (
            SELECT COUNT(*) AS active_panels_count
            FROM efhc_core.panels p
            WHERE p.global_id = u.global_id
              AND p.is_active = TRUE
              AND p.expires_at > CURRENT_TIMESTAMP
              AND COALESCE(p.meta ->> 'protectively_voided', 'false') <> 'true'
        ) panel_stats ON TRUE
        WHERE
            :is_empty = TRUE
            OR CAST(u.global_id AS TEXT) LIKE :pref
            OR COALESCE(u.username, '') ILIKE :username_pref
        ORDER BY u.global_id DESC
        LIMIT :limit
        """)
    r: Result = await db.execute(
        sql,
        {
            "is_empty": is_empty,
            "pref": f"{prefix}%",
            "username_pref": f"{prefix}%",
            "limit": int(limit),
        },
    )

    return r.fetchall()


async def resolve_provider_rows(db: AsyncSession, *, subject: str, username: str, global_id_value: int | None) -> list[int]:
    sql = text(
        """
        WITH identity_matches AS (
            SELECT u.global_id
              FROM efhc_core.users u
             WHERE :global_id_value IS NOT NULL
               AND u.global_id = :global_id_value
            UNION
            SELECT u.global_id
              FROM efhc_core.users u
             WHERE COALESCE(u.username, '') <> ''
               AND LOWER(u.username) = LOWER(:username)
            UNION
            SELECT ui.global_id
              FROM efhc_core.user_identities ui
             WHERE ui.provider_subject = :subject
               AND ui.status = 'active'
               AND ui.is_verified = TRUE
               AND ui.verified_at IS NOT NULL
            UNION
            SELECT wb.global_id
              FROM efhc_core.wallet_bindings wb
             WHERE wb.wallet_address = :subject
               AND wb.is_active = TRUE
               AND wb.proof_verified = TRUE
        )
        SELECT DISTINCT global_id
          FROM identity_matches
         ORDER BY global_id
         LIMIT 2
        """
    )
    result = await db.execute(
        sql,
        {
            "subject": subject,
            "username": username,
            "global_id_value": global_id_value,
        },
    )
    rows = [int(row.global_id) for row in result.fetchall()]

    return rows


async def get_detail_row(db: AsyncSession, *, global_id: str):
    sql = text("""
        SELECT
            u.global_id,
            u.username,
            COALESCE(u.is_active, TRUE) AS is_active,
            COALESCE(u.is_vip, FALSE) AS is_vip,
            u.vip_since,
            u.vip_checked_at,
            wallet.wallet_address AS ton_wallet,
            COALESCE(u.main_balance, 0) AS main_balance,
            COALESCE(u.bonus_balance, 0) AS bonus_balance,
            COALESCE(u.available_kwh, 0) AS available_kwh,
            COALESCE(u.total_generated_kwh, 0) AS total_generated_kwh,
            COALESCE(panel_stats.active_panels_count, 0) AS active_panels_count,
            u.last_seen_at,
            u.last_sync_at,
            u.created_at,
            u.updated_at
        FROM efhc_core.users u
        LEFT JOIN LATERAL (
            SELECT wb.wallet_address
            FROM efhc_core.wallet_bindings wb
            WHERE wb.global_id = u.global_id
              AND wb.is_active = TRUE
              AND wb.proof_verified = TRUE
            ORDER BY wb.is_primary DESC, wb.id ASC
            LIMIT 1
        ) wallet ON TRUE
        LEFT JOIN LATERAL (
            SELECT COUNT(*) AS active_panels_count
            FROM efhc_core.panels p
            WHERE p.global_id = u.global_id
              AND p.is_active = TRUE
              AND p.expires_at > CURRENT_TIMESTAMP
              AND COALESCE(p.meta ->> 'protectively_voided', 'false') <> 'true'
        ) panel_stats ON TRUE
        WHERE u.global_id = :global_id
        LIMIT 1
        """)
    r: Result = await db.execute(sql, {"global_id": int(global_id)})
    row = r.first()
    return row
