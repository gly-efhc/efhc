from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def read_admin_whitelist(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
SELECT
    aw.id,
    aw.global_id,
    aw.tg_id,
    (
        SELECT ar.role::text
        FROM efhc_admin.admin_role AS ar
        WHERE ar.admin_id = aw.id
        ORDER BY
            CASE ar.role::text
                WHEN 'superadmin' THEN 3
                WHEN 'admin' THEN 2
                WHEN 'support' THEN 2
                WHEN 'auditor' THEN 1
                ELSE 0
            END DESC,
            ar.created_at ASC
        LIMIT 1
    ) AS role,
    COALESCE(aw.is_active, TRUE) AS is_active
FROM efhc_admin.admin_whitelist AS aw
JOIN efhc_core.users AS u
  ON u.global_id = aw.global_id
 AND u.is_active IS TRUE
WHERE aw.global_id = :global_id
LIMIT 1
"""
        ),
        params,
    )


async def read_admin_nft_role(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
SELECT nft.id, ui.global_id, nft.role, nft.nft_id, nft.is_active
FROM efhc_admin.admin_nft_whitelist AS nft
JOIN efhc_core.user_identities AS ui
  ON ui.provider = 'ton'
 AND ui.provider_subject = nft.ton_wallet_id
JOIN efhc_core.users AS u
  ON u.global_id = ui.global_id
 AND u.is_active IS TRUE
WHERE ui.global_id = :global_id
  AND ui.status = 'active'
  AND ui.is_verified = TRUE
  AND ui.verified_at IS NOT NULL
  AND nft.source = 'env_nft'
  AND nft.nft_id IS NOT NULL
  AND nft.is_active = TRUE
  AND nft.revoked_at IS NULL
  AND nft.updated_at >= NOW() - (:max_age * INTERVAL '1 second')
ORDER BY ui.is_primary DESC, ui.verified_at DESC, nft.id ASC
LIMIT 1
"""
        ),
        params,
    )
