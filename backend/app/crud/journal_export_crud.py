"""Physical persistence for the single journal export checkpoint."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.journal_export_models import UserJournalExportCheckpoint

_CHECKPOINT = UserJournalExportCheckpoint
_ACTIVE = ("pending", "sending", "uncertain")


async def read_checkpoint(db: AsyncSession, global_id: int):
    return await db.get(_CHECKPOINT, global_id)


async def lock_checkpoint(db: AsyncSession, global_id: int, now: datetime, claim_id: str):
    zero = Decimal("0.00000000")
    stmt = insert(_CHECKPOINT).values(
        global_id=global_id, last_free_at=None, claim_id=claim_id,
        state="rejected", lease_until=now, paid=False,
        reserved_bonus=zero, reserved_main=zero,
    ).on_conflict_do_nothing(index_elements=[_CHECKPOINT.global_id])
    await db.execute(stmt)
    return (await db.execute(
        select(_CHECKPOINT).where(_CHECKPOINT.global_id == global_id).with_for_update()
    )).scalar_one()


async def lock_expired_checkpoint(db: AsyncSession, global_id: int, now: datetime, *,
                                  claim_id: str | None = None, skip_locked: bool = False):
    query = select(_CHECKPOINT).where(
        _CHECKPOINT.global_id == global_id,
        _CHECKPOINT.state.in_(_ACTIVE), _CHECKPOINT.lease_until <= now,
    )
    if claim_id is not None:
        query = query.where(_CHECKPOINT.claim_id == claim_id)
    return (await db.execute(query.with_for_update(skip_locked=skip_locked))).scalar_one_or_none()


async def lock_claim_state(db: AsyncSession, global_id: int, claim_id: str, state: str):
    return (await db.execute(
        select(_CHECKPOINT).where(
            _CHECKPOINT.global_id == global_id,
            _CHECKPOINT.claim_id == claim_id,
            _CHECKPOINT.state == state,
        ).with_for_update()
    )).scalar_one_or_none()


async def expired_claim_keys(db: AsyncSession, now: datetime, limit: int):
    return (await db.execute(
        select(_CHECKPOINT.global_id, _CHECKPOINT.claim_id)
        .where(_CHECKPOINT.state.in_(_ACTIVE), _CHECKPOINT.lease_until <= now)
        .order_by(_CHECKPOINT.lease_until).limit(limit)
    )).all()
