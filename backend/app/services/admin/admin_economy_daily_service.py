"""One actual stock sample/day and one missed flow day per tick.

Only this aggregate table is written. Monthly snapshots and money
operations are unaffected; missed stock observations stay unknown.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any, cast

from app.core.database_core import db_session
from app.crud.admin import admin_economy_report_crud as report_crud
from app.models.economy_monthly_snapshot_models import (
    EconomyDailySnapshot,
)
from app.services.admin.admin_economy_period_values import (
    STOCK_KEYS, bank_values, stock_values,
)
from app.services.financial_retention_foundation_service import (
    FINANCIAL_EXECUTION_DAYS,
)
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

_LOCK = 386924107653
_RETRY = timedelta(seconds=600)
_next_due: datetime | None = None


def is_due(now: datetime) -> bool:
    return _next_due is None or now >= _next_due


def midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)


async def read_days(
    db: AsyncSession, *, start: date, end: date,
) -> list[EconomyDailySnapshot]:
    stmt = (select(EconomyDailySnapshot)
            .where(EconomyDailySnapshot.day_start >= start)
            .where(EconomyDailySnapshot.day_start < end)
            .order_by(EconomyDailySnapshot.day_start))
    return list((await db.execute(stmt)).scalars())


async def _missing_day(
    db: AsyncSession, *, now: datetime,
) -> date | None:
    # Inspect at most 370 calendar keys; choose one absent flow day.
    # Do not invent history before activation or after retention.
    cutoff = (now - timedelta(days=FINANCIAL_EXECUTION_DAYS)).date()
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
    """), {"cutoff": cutoff + timedelta(days=1), "today": now.date()})
    return cast(date | None, row.scalar_one_or_none())


async def _save_flow(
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


async def _save_stock(
    db: AsyncSession, *, row: Any, now: datetime,
) -> bool:
    sample = row.get("snapshot_as_of")
    if sample is None:
        return False
    as_of = sample.astimezone(UTC)
    # Actual observation only; never attach a present stock to a missed day.
    if as_of.date() != now.date() or as_of > now:
        return False
    values = stock_values(row)
    if values["stock_reserve"] is None:
        return False
    pending_as_of = row["as_of"].astimezone(UTC)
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
    return True


async def collect_one(
    db: AsyncSession, *, now: datetime,
) -> tuple[str, datetime]:
    from app.services.admin.admin_economy_monthly_export import (
        _partial_values,
    )

    locked = await db.execute(text(
        "SELECT pg_try_advisory_xact_lock(:key)"
    ), {"key": _LOCK})
    if not locked.scalar_one():
        return "locked", now + _RETRY
    day = await _missing_day(db, now=now)
    today = now.date()
    observed = await db.get(EconomyDailySnapshot, today)
    if (day is None and observed is not None and
            observed.stocks is not None):
        return "not_due", midnight(today + timedelta(days=1))
    # Stock-only retry uses the bounded completed-day projection.
    target = day if day is not None else today - timedelta(days=1)
    lower = midnight(target)
    upper = midnight(target + timedelta(days=1))
    row = await report_crud.read_monthly_economy_source(
        db, period_start=lower, period_end=upper,
    )
    computed_at = row["as_of"].astimezone(UTC)
    if computed_at < upper:
        return "not_due", now + _RETRY
    if day is not None:
        amounts = _partial_values(row)
        values = {key: value for key, value in amounts.items()
                  if key not in STOCK_KEYS}
        values.update(await bank_values(db, start=lower, end=upper,
                                        now=computed_at))
        incomplete = (row["missing_proof_count"] > 0
                      or row["unassigned_confirmation_count"] > 0)
        await _save_flow(
            db, day=day, computed_at=computed_at,
            coverage=("expired_possible" if incomplete
                      else "retained_verified"),
            values=values,
        )
    if observed is None or observed.stocks is None:
        await _save_stock(db, row=row, now=computed_at)
    return "recorded" if day is not None else "sampled", now + _RETRY


async def run_once() -> dict[str, Any]:
    global _next_due
    now = datetime.now(UTC)
    if not is_due(now):
        return {"status": "ok", "state": "not_due"}
    async with db_session() as db:
        async with db.begin():
            state, due = await collect_one(db, now=now)
    _next_due = due
    return {"status": "ok", "state": state,
            "next_due_at": due.isoformat()}
