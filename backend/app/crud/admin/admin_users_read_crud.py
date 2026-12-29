from __future__ import annotations

from typing import Any

from app.lib.ton_address import (
    TonAddressError,
    canonicalize_ton_address,
)
from app.models.referral_models import ReferralLink
from sqlalchemy import func, select, text
from sqlalchemy.engine import Result
from sqlalchemy.ext.asyncio import AsyncSession


async def search_rows(db: AsyncSession, *, q: str, limit: int):
    prefix = q.strip()
    is_empty = prefix == ""

    sql = text(
        '\n        SELECT\n            u.global_id,\n            '
        'u.username,\n            COALESCE(u.is_active, TRUE) AS '
        'is_active,\n            COALESCE(u.is_vip, FALSE) AS is_vip,\n'
        '            wallet.wallet_address AS ton_wallet,\n            '
        'COALESCE(u.main_balance, 0) AS main_balance,\n            '
        'COALESCE(u.bonus_balance, 0) AS bonus_balance,\n            '
        'COALESCE(u.available_kwh, 0) AS available_kwh,\n            '
        'COALESCE(u.total_generated_kwh, 0) AS total_generated_kwh,\n  '
        '          COALESCE(panel_stats.active_panels_count, 0) AS '
        'active_panels_count,\n            u.last_seen_at,\n           '
        " COALESCE(u.meta->>'temporal_energy_enabled','false')='true' "
        'AS temporal_enabled\n        FROM efhc_core.users u\n        '
        'LEFT JOIN LATERAL (\n            SELECT wb.wallet_address\n   '
        '         FROM efhc_core.wallet_bindings wb\n            WHERE '
        'wb.global_id = u.global_id\n              AND wb.is_active = '
        'TRUE\n              AND wb.proof_verified = TRUE\n            '
        'ORDER BY wb.is_primary DESC, wb.id ASC\n            LIMIT 1\n '
        '       ) wallet ON TRUE\n        LEFT JOIN LATERAL (\n        '
        '    SELECT COUNT(*) AS active_panels_count\n            FROM '
        'efhc_core.panels p\n            WHERE p.global_id = '
        'u.global_id\n              AND p.is_active = TRUE\n           '
        '   AND p.expires_at > CURRENT_TIMESTAMP\n              AND '
        "COALESCE(p.meta ->> 'protectively_voided', 'false') <> "
        "'true'\n        ) panel_stats ON TRUE\n        WHERE\n        "
        '    :is_empty = TRUE\n            OR CAST(u.global_id AS '
        "TEXT) LIKE :pref\n            OR COALESCE(u.username, '') "
        'ILIKE :username_pref\n        ORDER BY u.global_id DESC\n     '
        '   LIMIT :limit\n        '
    )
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


async def resolve_provider_rows(
    db: AsyncSession,
    *,
    subject: str,
    username: str,
    global_id_value: int | None,
) -> list[int]:
    ton_wallet: str | None
    try:
        ton_wallet = canonicalize_ton_address(subject)
    except TonAddressError:
        ton_wallet = None

    sql = text(
        
            '\n        WITH identity_matches AS (\n            SELECT '
            'u.global_id\n              FROM efhc_core.users u\n       '
            '      WHERE u.global_id = CAST(:global_id_value AS '
            'BIGINT)\n            UNION\n            SELECT '
            'u.global_id\n              FROM efhc_core.users u\n       '
            "      WHERE COALESCE(u.username, '') <> ''\n              "
            ' AND LOWER(u.username) = LOWER(:username)\n            '
            'UNION\n            SELECT ui.global_id\n              '
            'FROM efhc_core.user_identities ui\n             WHERE '
            '(ui.provider_subject = :subject\n                    OR '
            "(ui.provider = 'ton' AND ui.provider_subject = "
            ":ton_wallet))\n               AND ui.status = 'active'\n  "
            '             AND ui.is_verified = TRUE\n               '
            'AND ui.verified_at IS NOT NULL\n            UNION\n       '
            '     SELECT wb.global_id\n              FROM '
            'efhc_core.wallet_bindings wb\n             WHERE '
            '(wb.wallet_address = :subject OR wb.wallet_address = '
            ':ton_wallet)\n               AND wb.is_active = TRUE\n    '
            '           AND wb.proof_verified = TRUE\n        )\n      '
            '  SELECT DISTINCT global_id\n          FROM '
            'identity_matches\n         ORDER BY global_id\n         '
            'LIMIT 2\n        '
        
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
    sql = text(
        '\n        SELECT\n            u.global_id,\n            '
        'u.username,\n            COALESCE(u.is_active, TRUE) AS '
        'is_active,\n            COALESCE(u.is_vip, FALSE) AS is_vip,\n'
        '            u.vip_since,\n            u.vip_checked_at,\n     '
        '       wallet.wallet_address AS ton_wallet,\n            '
        'COALESCE(u.main_balance, 0) AS main_balance,\n            '
        'COALESCE(u.bonus_balance, 0) AS bonus_balance,\n            '
        'COALESCE(u.available_kwh, 0) AS available_kwh,\n            '
        'COALESCE(u.total_generated_kwh, 0) AS total_generated_kwh,\n  '
        '          COALESCE(panel_stats.active_panels_count, 0) AS '
        'active_panels_count,\n            u.last_seen_at,\n           '
        ' u.last_sync_at,\n            u.created_at,\n            '
        'u.updated_at,\n            COALESCE(social.handles, '
        "'[]'::jsonb) AS public_social_handles,\n            "
        "COALESCE(u.meta->>'temporal_energy_enabled','false')='true' "
        'AS temporal_enabled\n        FROM efhc_core.users u\n        '
        'LEFT JOIN LATERAL (\n            SELECT wb.wallet_address\n   '
        '         FROM efhc_core.wallet_bindings wb\n            WHERE '
        'wb.global_id = u.global_id\n              AND wb.is_active = '
        'TRUE\n              AND wb.proof_verified = TRUE\n            '
        'ORDER BY wb.is_primary DESC, wb.id ASC\n            LIMIT 1\n '
        '       ) wallet ON TRUE\n        LEFT JOIN LATERAL (\n        '
        '    SELECT COUNT(*) AS active_panels_count\n            FROM '
        'efhc_core.panels p\n            WHERE p.global_id = '
        'u.global_id\n              AND p.is_active = TRUE\n           '
        '   AND p.expires_at > CURRENT_TIMESTAMP\n              AND '
        "COALESCE(p.meta ->> 'protectively_voided', 'false') <> "
        "'true'\n        ) panel_stats ON TRUE\n        LEFT JOIN "
        "LATERAL (\n            SELECT jsonb_agg(jsonb_build_object('pr"
        "ovider', h.provider, 'username', h.username)\n                "
        "ORDER BY CASE WHEN h.provider = 'telegram' THEN 0 ELSE 1 END, "
        'h.provider, h.username) AS handles\n            FROM (\n      '
        '          SELECT DISTINCT ui.provider,\n                    '
        "regexp_replace(btrim(ui.metadata->>'username'), '^@', '') AS "
        'username\n                FROM efhc_core.user_identities ui\n '
        '               WHERE ui.global_id = u.global_id\n             '
        "     AND ui.provider IN ('telegram', 'facebook', 'discord', "
        "'github')\n                  AND ui.is_verified = TRUE AND "
        "ui.status = 'active' AND ui.verified_at IS NOT NULL\n         "
        "         AND jsonb_typeof(ui.metadata->'username') = "
        "'string'\n            ) h\n            WHERE h.username ~ "
        "'^[A-Za-z0-9_.-]{1,64}$' AND h.username ~ '[A-Za-z_]'\n       "
        ' ) social ON TRUE\n        WHERE u.global_id = :global_id\n   '
        '     LIMIT 1\n        '
    )
    r: Result = await db.execute(sql, {"global_id": int(global_id)})
    row = r.first()
    return row


async def read_user_balance_snapshot(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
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
        ),
        params,
    )


async def read_user_panels_progress(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                '\n            SELECT COUNT(1) AS total_panels,\n      '
                '             SUM(CASE WHEN is_active THEN 1 ELSE 0 '
                'END)\n                       AS active_panels,\n      '
                '             SUM(CASE WHEN is_active THEN 0 ELSE 1 '
                'END)\n                       AS expired_panels,\n     '
                '              COALESCE(SUM(COALESCE(generated_kwh, '
                '0)), 0)\n                       AS total_gen\n        '
                '      FROM efhc_core.panels\n             WHERE '
                'global_id = :global_id\n               AND '
                "COALESCE(meta ->> 'protectively_voided', 'false') <> "
                "'true'\n            "
            
        ),
        params,
    )


async def count_user_referrals(db: AsyncSession, global_id: int):
    return await db.scalar(
        select(func.count(ReferralLink.id)).where(
            ReferralLink.inviter_global_id == int(global_id)
        )
    )


async def count_active_user_referrals(db: AsyncSession, global_id: int):
    return await db.scalar(
        select(func.count(ReferralLink.id)).where(
            ReferralLink.inviter_global_id == int(global_id),
            ReferralLink.activated_at.isnot(None),
        )
    )


async def search_user_prefix(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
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
        ),
        params,
    )
