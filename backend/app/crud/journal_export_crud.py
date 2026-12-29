"""Physical persistence for the single journal export checkpoint."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from app.models.journal_export_models import UserJournalExportCheckpoint
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

_ACTIVE = ("pending", "sending", "uncertain")


async def read_checkpoint(db: AsyncSession, global_id: int):
    return await db.get(UserJournalExportCheckpoint, global_id)


async def lock_checkpoint(
    db: AsyncSession, global_id: int, now: datetime, claim_id: str
):
    zero = Decimal("0.00000000")
    stmt = (
        insert(UserJournalExportCheckpoint)
        .values(
            global_id=global_id,
            last_free_at=None,
            claim_id=claim_id,
            state="rejected",
            lease_until=now,
            paid=False,
            reserved_bonus=zero,
            reserved_main=zero,
        )
        .on_conflict_do_nothing(
            index_elements=[UserJournalExportCheckpoint.global_id]
        )
    )
    await db.execute(stmt)
    return (
        await db.execute(
            select(UserJournalExportCheckpoint)
            .where(UserJournalExportCheckpoint.global_id == global_id)
            .with_for_update()
        )
    ).scalar_one()


async def lock_expired_checkpoint(
    db: AsyncSession,
    global_id: int,
    now: datetime,
    *,
    claim_id: str | None = None,
    skip_locked: bool = False,
):
    query = select(UserJournalExportCheckpoint).where(
        UserJournalExportCheckpoint.global_id == global_id,
        UserJournalExportCheckpoint.state.in_(_ACTIVE),
        UserJournalExportCheckpoint.lease_until <= now,
    )
    if claim_id is not None:
        query = query.where(
            UserJournalExportCheckpoint.claim_id == claim_id
        )
    return (
        await db.execute(query.with_for_update(skip_locked=skip_locked))
    ).scalar_one_or_none()


async def lock_claim_state(
    db: AsyncSession, global_id: int, claim_id: str, state: str
):
    return (
        await db.execute(
            select(UserJournalExportCheckpoint)
            .where(
                UserJournalExportCheckpoint.global_id == global_id,
                UserJournalExportCheckpoint.claim_id == claim_id,
                UserJournalExportCheckpoint.state == state,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()


async def expired_claim_keys(
    db: AsyncSession, now: datetime, limit: int
):
    return (
        await db.execute(
            select(
                UserJournalExportCheckpoint.global_id,
                UserJournalExportCheckpoint.claim_id,
            )
            .where(
                UserJournalExportCheckpoint.state.in_(_ACTIVE),
                UserJournalExportCheckpoint.lease_until <= now,
            )
            .order_by(UserJournalExportCheckpoint.lease_until)
            .limit(limit)
        )
    ).all()
