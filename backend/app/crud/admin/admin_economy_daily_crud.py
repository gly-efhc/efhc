"""Daily economy storage; only the aggregate table may be mutated."""
from __future__ import annotations

from datetime import date, datetime
from typing import cast

from app.models.economy_monthly_snapshot_models import (
    EconomyDailySnapshot,
)
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

_LOCK = 386924107653


async def try_lock(db: AsyncSession) -> bool:
    result = await db.execute(text(
        "SELECT pg_try_advisory_xact_lock(:key)"
    ), {"key": _LOCK})
    return bool(result.scalar_one())


async def has_bank(db: AsyncSession) -> bool:
    row = await db.execute(text(
        "SELECT EXISTS (SELECT 1 FROM efhc_core.bank_balance "
        "WHERE key='EFHC_MAIN')"
    ))
    return bool(row.scalar_one())


async def read_day(
    db: AsyncSession, *, day: date,
) -> EconomyDailySnapshot | None:
    return await db.get(EconomyDailySnapshot, day)


async def read_days(
    db: AsyncSession, *, start: date, end: date,
) -> list[EconomyDailySnapshot]:
    stmt = (select(EconomyDailySnapshot)
            .where(EconomyDailySnapshot.day_start >= start)
            .where(EconomyDailySnapshot.day_start < end)
            .order_by(EconomyDailySnapshot.day_start))
    return list((await db.execute(stmt)).scalars())


async def missing_day(
    db: AsyncSession, *, today: date, cutoff: date,
) -> date | None:
    # Inspect at most 370 calendar keys; choose one absent flow day.
    # Do not invent history before activation or after retention.
    row = await db.execute(text("""
        SELECT candidate.day::date FROM generate_series(
            greatest(CAST(:cutoff AS date), (SELECT
                (created_at AT TIME ZONE 'UTC')::date
                FROM efhc_core.bank_balance WHERE key='EFHC_MAIN')),
            CAST(:today AS date) - 1, interval '1 day'
        ) candidate(day)
        LEFT JOIN efhc_core.economy_daily_snapshot saved
          ON saved.day_start=candidate.day::date
        WHERE saved.flows IS NULL
          AND EXISTS (SELECT 1 FROM efhc_core.bank_balance
                     WHERE key='EFHC_MAIN')
        ORDER BY candidate.day LIMIT 1
    """), {"cutoff": cutoff, "today": today})
    return cast(date | None, row.scalar_one_or_none())


async def save_flow(
    db: AsyncSession, *, day: date, computed_at: datetime,
    coverage: str, values: dict[str, str | None],
) -> None:
    model = EconomyDailySnapshot
    stmt = insert(model).values(
        day_start=day, computed_at=computed_at, coverage=coverage,
        flows=values,
    )
    await db.execute(stmt.on_conflict_do_update(
        index_elements=[model.day_start],
        set_={"computed_at": stmt.excluded.computed_at,
              "coverage": stmt.excluded.coverage,
              "flows": stmt.excluded.flows},
        where=model.flows.is_(None),
    ))


async def save_stock(
    db: AsyncSession, *, as_of: datetime, pending_as_of: datetime,
    values: dict[str, str | None],
) -> None:
    model = EconomyDailySnapshot
    stmt = insert(model).values(
        day_start=as_of.date(), stock_as_of=as_of, stocks=values,
        pending_held_as_of=pending_as_of,
    )
    await db.execute(stmt.on_conflict_do_update(
        index_elements=[model.day_start],
        set_={"stock_as_of": stmt.excluded.stock_as_of,
              "stocks": stmt.excluded.stocks,
              "pending_held_as_of": stmt.excluded.pending_held_as_of},
        where=model.stocks.is_(None),
    ))
