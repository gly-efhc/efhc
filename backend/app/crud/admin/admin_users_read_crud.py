from __future__ import annotations

from app.lib.ton_address import TonAddressError, canonicalize_ton_address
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
            u.last_seen_at,
            COALESCE(u.meta->>'temporal_energy_enabled','false')='true' AS temporal_enabled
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
    ton_wallet: str | None
    try:
        ton_wallet = canonicalize_ton_address(subject)
    except TonAddressError:
        ton_wallet = None

    sql = text(
        """
        WITH identity_matches AS (
            SELECT u.global_id
              FROM efhc_core.users u
             WHERE u.global_id = CAST(:global_id_value AS BIGINT)
            UNION
            SELECT u.global_id
              FROM efhc_core.users u
             WHERE COALESCE(u.username, '') <> ''
               AND LOWER(u.username) = LOWER(:username)
            UNION
            SELECT ui.global_id
              FROM efhc_core.user_identities ui
             WHERE (ui.provider_subject = :subject
                    OR (ui.provider = 'ton' AND ui.provider_subject = :ton_wallet))
               AND ui.status = 'active'
               AND ui.is_verified = TRUE
               AND ui.verified_at IS NOT NULL
            UNION
            SELECT wb.global_id
              FROM efhc_core.wallet_bindings wb
             WHERE (wb.wallet_address = :subject OR wb.wallet_address = :ton_wallet)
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
            "ton_wallet": ton_wallet,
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
            u.updated_at,
            COALESCE(social.handles, '[]'::jsonb) AS public_social_handles,
            COALESCE(u.meta->>'temporal_energy_enabled','false')='true' AS temporal_enabled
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
        LEFT JOIN LATERAL (
            SELECT jsonb_agg(jsonb_build_object('provider', h.provider, 'username', h.username)
                ORDER BY CASE WHEN h.provider = 'telegram' THEN 0 ELSE 1 END, h.provider, h.username) AS handles
            FROM (
                SELECT DISTINCT ui.provider,
                    regexp_replace(btrim(ui.metadata->>'username'), '^@', '') AS username
                FROM efhc_core.user_identities ui
                WHERE ui.global_id = u.global_id
                  AND ui.provider IN ('telegram', 'facebook', 'discord', 'github')
                  AND ui.is_verified = TRUE AND ui.status = 'active' AND ui.verified_at IS NOT NULL
                  AND jsonb_typeof(ui.metadata->'username') = 'string'
            ) h
            WHERE h.username ~ '^[A-Za-z0-9_.-]{1,64}        LIMIT 1
        """)
    r: Result = await db.execute(sql, {"global_id": int(global_id)})
    row = r.first()
    return row


from typing import Any
from sqlalchemy import func, select
from app.models.referral_models import ReferralLink


async def read_user_balance_snapshot(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
            """
            SELECT global_id,
                   COALESCE(is_vip, FALSE) AS is_vip,
                   COALESCE(main_balance, 0) AS main_balance,
                   COALESCE(bonus_balance, 0) AS bonus_balance,
                   COALESCE(available_kwh, 0) AS available_kwh,
                   COALESCE(total_generated_kwh, 0)
                       AS total_generated_kwh,
                   created_at, updated_at
              FROM efhc_core.users
             WHERE global_id = :global_id
             LIMIT 1
            """
        ), params)


async def read_user_panels_progress(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
            """
            SELECT COUNT(1) AS total_panels,
                   SUM(CASE WHEN is_active THEN 1 ELSE 0 END)
                       AS active_panels,
                   SUM(CASE WHEN is_active THEN 0 ELSE 1 END)
                       AS expired_panels,
                   COALESCE(SUM(COALESCE(generated_kwh, 0)), 0)
                       AS total_gen
              FROM efhc_core.panels
             WHERE global_id = :global_id
               AND COALESCE(meta ->> 'protectively_voided', 'false') <> 'true'
            """
        ), params)


async def count_user_referrals(db: AsyncSession, global_id: int):
    return await db.scalar(select(func.count(ReferralLink.id)).where(
            ReferralLink.inviter_global_id == int(global_id)
        ))


async def count_active_user_referrals(db: AsyncSession, global_id: int):
    return await db.scalar(select(func.count(ReferralLink.id)).where(
            ReferralLink.inviter_global_id == int(global_id),
            ReferralLink.activated_at.isnot(None),
        ))


async def search_user_prefix(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
                """
                SELECT global_id,
                       COALESCE(is_vip, FALSE) AS is_vip,
                       COALESCE(main_balance, 0) AS main_balance,
                       COALESCE(bonus_balance, 0) AS bonus_balance
                  FROM efhc_core.users
                 WHERE CAST(global_id AS TEXT) LIKE :prefix
                 ORDER BY global_id
                 LIMIT :limit
                """
            ), params)
 AND h.username ~ '[A-Za-z_]'
        ) social ON TRUE
        WHERE u.global_id = :global_id
        LIMIT 1
        """)
    r: Result = await db.execute(sql, {"global_id": int(global_id)})
    row = r.first()
    return row


from typing import Any
from sqlalchemy import func, select
from app.models.referral_models import ReferralLink


async def read_user_balance_snapshot(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
            """
            SELECT global_id,
                   COALESCE(is_vip, FALSE) AS is_vip,
                   COALESCE(main_balance, 0) AS main_balance,
                   COALESCE(bonus_balance, 0) AS bonus_balance,
                   COALESCE(available_kwh, 0) AS available_kwh,
                   COALESCE(total_generated_kwh, 0)
                       AS total_generated_kwh,
                   created_at, updated_at
              FROM efhc_core.users
             WHERE global_id = :global_id
             LIMIT 1
            """
        ), params)


async def read_user_panels_progress(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
            """
            SELECT COUNT(1) AS total_panels,
                   SUM(CASE WHEN is_active THEN 1 ELSE 0 END)
                       AS active_panels,
                   SUM(CASE WHEN is_active THEN 0 ELSE 1 END)
                       AS expired_panels,
                   COALESCE(SUM(COALESCE(generated_kwh, 0)), 0)
                       AS total_gen
              FROM efhc_core.panels
             WHERE global_id = :global_id
               AND COALESCE(meta ->> 'protectively_voided', 'false') <> 'true'
            """
        ), params)


async def count_user_referrals(db: AsyncSession, global_id: int):
    return await db.scalar(select(func.count(ReferralLink.id)).where(
            ReferralLink.inviter_global_id == int(global_id)
        ))


async def count_active_user_referrals(db: AsyncSession, global_id: int):
    return await db.scalar(select(func.count(ReferralLink.id)).where(
            ReferralLink.inviter_global_id == int(global_id),
            ReferralLink.activated_at.isnot(None),
        ))


async def search_user_prefix(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
                """
                SELECT global_id,
                       COALESCE(is_vip, FALSE) AS is_vip,
                       COALESCE(main_balance, 0) AS main_balance,
                       COALESCE(bonus_balance, 0) AS bonus_balance
                  FROM efhc_core.users
                 WHERE CAST(global_id AS TEXT) LIKE :prefix
                 ORDER BY global_id
                 LIMIT :limit
                """
            ), params)
