(
    'Persistence primitives for canonical identity owner resolution '
    'and replay.\n\nNo business decisions or transaction lifecycle '
    'control belong here.\n'
)

from __future__ import annotations

from app.models.user_models import User
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession


async def read_active_owner_global_id(db: AsyncSession, *, gid: int):
    return (
        await db.execute(
            text(
                """
                SELECT global_id
                  FROM efhc_core.users
                 WHERE global_id = :global_id
                   AND is_active IS TRUE
                 LIMIT 1
                """
            ),
            {"global_id": gid},
        )
    ).scalar_one_or_none()


async def lock_financial_owner_row(
    db: AsyncSession, *, validated_global_id: int
):
    statement = (
        select(User.global_id, User.is_active)
        .where(User.global_id == validated_global_id)
        .limit(1)
        .with_for_update()
    )
    return (await db.execute(statement)).first()


async def read_verified_telegram_subject_rows(
    db: AsyncSession, *, gid: int, provider: str
):
    return (
        await db.execute(
            text(
                """
                SELECT provider_subject
                  FROM efhc_core.user_identities
                 WHERE global_id = :global_id
                   AND provider = :provider
                   AND provider_tenant = 'default'
                   AND status = 'active'
                   AND is_verified = TRUE
                 ORDER BY is_primary DESC, id ASC
                """
            ),
            {
                "global_id": gid,
                "provider": provider,
            },
        )
    ).all()


async def read_historical_idempotency_row(
    db: AsyncSession, *, canonical: str, legacy: str | None
):
    return (
        await db.execute(
            text(
                """
                SELECT idempotency_key
                FROM efhc_core.efhc_transfers_log
                WHERE idempotency_key = :canonical_key
                   OR (
                       CAST(:legacy_key AS TEXT) IS NOT NULL
                       AND idempotency_key = CAST(:legacy_key AS TEXT)
                   )
                ORDER BY
                    CASE
                        WHEN idempotency_key = :canonical_key THEN 0
                        ELSE 1
                    END
                LIMIT 1
                """
            ),
            {
                "canonical_key": canonical,
                "legacy_key": legacy,
            },
        )
    ).first()
