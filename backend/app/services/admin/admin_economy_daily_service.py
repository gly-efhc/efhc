"""One actual stock sample/day and one missed flow day per tick.

Only this aggregate table is written. Monthly snapshots and money
operations are unaffected; missed stock observations stay unknown.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from app.core.database_core import db_session
from app.core.logging_core import get_logger
from app.crud import bank_metrics_snapshot_crud as bank_crud
from app.crud.admin import admin_economy_report_crud as report_crud
from app.crud.admin import admin_economy_daily_crud as crud
from app.services.admin.admin_economy_period_values import (
    STOCK_KEYS, bank_values, stock_values,
)
from app.services.financial_retention_foundation_service import (
    FINANCIAL_EXECUTION_DAYS,
)
from app.services.bank_metrics_snapshot_service import (
    calculate_bank_metrics_snapshot,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
_RETRY = timedelta(seconds=600)
_next_due: datetime | None = None


def is_due(now: datetime) -> bool:
    return _next_due is None or now >= _next_due


def midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)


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
    await crud.save_stock(db, as_of=as_of, pending_as_of=pending_as_of,
                          values=values)
    return True


async def _capture_stock(
    db: AsyncSession, *, row: Any,
) -> bool:
    # Independent of any ADMIN request or cached singleton. Use the
    # canonical Bank read once per successful observed UTC day.
    # A timeout cannot discard already-confirmed completed-day flows.
    try:
        async with db.begin_nested():
            await bank_crud.set_snapshot_statement_timeout(db)
            source = await bank_crud.read_snapshot_source(db)
            observed_at = source["source_as_of"].astimezone(UTC)
            metrics = calculate_bank_metrics_snapshot(dict(source))
            return await _save_stock(db, row={
                **metrics, "snapshot_as_of": observed_at,
                "as_of": row["as_of"],
                "pending_held_efhc": row["pending_held_efhc"],
            }, now=observed_at)
    except (SQLAlchemyError, ValueError, OverflowError) as exc:
        logger.warning("Economy daily stock sample failed: %s",
                       type(exc).__name__)
        return False


async def collect_one(
    db: AsyncSession, *, now: datetime,
) -> tuple[str, datetime]:
    from app.services.admin.admin_economy_monthly_export import (
        _partial_values,
    )

    if not await crud.try_lock(db):
        return "locked", now + _RETRY
    if not await crud.has_bank(db):
        return "not_initialized", now + _RETRY
    today = now.date()
    cutoff = today - timedelta(days=FINANCIAL_EXECUTION_DAYS-1)
    day = await crud.missing_day(db, today=today, cutoff=cutoff)
    observed = await crud.read_day(db, day=today)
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
        await crud.save_flow(
            db, day=day, computed_at=computed_at,
            coverage=("expired_possible" if incomplete
                      else "retained_verified"),
            values=values,
        )
    if observed is None or observed.stocks is None:
        if not await _capture_stock(db, row=row):
            state = ("recorded_stock_pending" if day is not None
                     else "stock_pending")
            return state, now + _RETRY
    return "recorded" if day is not None else "sampled", now + _RETRY


def _result(state: str, due: datetime) -> dict[str, Any]:
    pending = state in {"recorded_stock_pending", "stock_pending"}
    result = {"status": "partial" if pending else "ok", "state": state,
              "next_due_at": due.isoformat()}
    if pending:
        result["error_code"] = "ECONOMY_DAILY_STOCK_PENDING"
    return result


async def run_once() -> dict[str, Any]:
    global _next_due
    now = datetime.now(UTC)
    if not is_due(now):
        return {"status": "ok", "state": "not_due"}
    async with db_session() as db:
        async with db.begin():
            state, due = await collect_one(db, now=now)
    _next_due = due
    return _result(state, due)
