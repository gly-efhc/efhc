(
    'Storage primitives for monetary request protection and '
    'external-event dedupe.\n\nTransaction ownership and limit '
    'decisions stay with the existing callers.\n'
)

from __future__ import annotations

from datetime import datetime

from app.models.admin_models import IdempotencyKey
from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession


async def claim_http_ttl_lock(
    db: AsyncSession,
    *,
    key: str,
    scope: str,
    fingerprint: str,
    global_id: int,
    now: datetime,
    expires_at: datetime,
):
    stmt = (
        pg_insert(IdempotencyKey)
        .values(
            key=key,
            scope=scope,
            request_fingerprint=fingerprint,
            global_id=int(global_id),
            used=False,
            expires_at=expires_at,
        )
        .on_conflict_do_update(
            index_elements=[IdempotencyKey.key],
            set_={
                "scope": scope,
                "request_fingerprint": fingerprint,
                "global_id": int(global_id),
                "used": False,
                "expires_at": expires_at,
            },
            where=or_(
                IdempotencyKey.expires_at.is_(None),
                IdempotencyKey.expires_at <= now,
            ),
        )
        .returning(IdempotencyKey.key)
    )
    return await db.execute(stmt)


async def lock_rate_limit_scope(db: AsyncSession, *, lock_key: str):
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
        {"lock_key": lock_key},
    )


async def count_active_rate_limit_slots(
    db: AsyncSession,
    *,
    scope: str,
    fingerprint: str,
    now: datetime,
) -> int:
    count_stmt = (
        select(func.count())
        .select_from(IdempotencyKey)
        .where(IdempotencyKey.scope == scope)
        .where(IdempotencyKey.request_fingerprint == fingerprint)
        .where(IdempotencyKey.expires_at.is_not(None))
        .where(IdempotencyKey.expires_at > now)
    )
    return int((await db.scalar(count_stmt)) or 0)


def add_rate_limit_slot(
    db: AsyncSession,
    *,
    nonce: str,
    scope: str,
    fingerprint: str,
    global_id: int,
    expires_at: datetime,
):
    db.add(
        IdempotencyKey(
            key=nonce,
            scope=scope,
            request_fingerprint=fingerprint,
            global_id=int(global_id),
            used=True,
            expires_at=expires_at,
        )
    )


async def claim_external_event(
    db: AsyncSession, *, provider: str, event_id: str
) -> bool:
    q = text(
        """
    INSERT INTO efhc_core.processed_external_events
            (provider, event_id)
        VALUES (:p, :e)
        ON CONFLICT (provider, event_id) DO NOTHING
        RETURNING 1
        """
    )
    r = await db.execute(q, {"p": provider, "e": event_id})
    return r.scalar_one_or_none() == 1
