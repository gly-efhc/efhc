"""One durable closed UTC month per existing maintenance pass."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, localcontext
from typing import Any

from app.core.database_core import db_session
from app.crud import bank_metrics_snapshot_crud as bank_crud
from app.crud.admin import (
    admin_economy_monthly_crud as crud,
    admin_economy_report_crud as report_crud,
)
from app.services.bank_metrics_snapshot_service import (
    calculate_bank_metrics_snapshot,
)
from app.services.financial_retention_foundation_service import (
    FINANCIAL_EXECUTION_DAYS,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

# Existing maintenance cadence is 600 seconds; sample only the adjacent
# closing slot, never today's stock for older unobserved months.
_SAMPLE_WINDOW = timedelta(seconds=600)
_next_due_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class MonthlyOutcome:
    state: str
    next_due_at: datetime


def _start(day: date) -> date:
    return day.replace(day=1)


def _next_month(start: date) -> date:
    return date(start.year + int(start.month == 12),
                1 if start.month == 12 else start.month + 1, 1)


def _utc_boundary(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)


def is_due(now: datetime) -> bool:
    return _next_due_at is None or now >= _next_due_at


def _atomic(value: Any, decimals: int) -> Decimal:
    amount = Decimal(str(value))
    if not amount.is_finite():
        raise ValueError("MONTHLY_INVALID_AMOUNT")
    with localcontext() as context:
        context.prec = max(48, len(amount.as_tuple().digits) + decimals)
        scaled = amount.scaleb(decimals)
        integral = scaled.to_integral_value()
        if scaled != integral:
            raise ValueError("MONTHLY_INVALID_PRECISION")
        return integral


def _near_boundary(as_of: datetime, boundary: datetime) -> bool:
    return timedelta(0) <= as_of - boundary <= _SAMPLE_WINDOW


async def _stock_sample(
    db: AsyncSession, *, boundary: datetime
) -> dict[str, Any]:
    # Sample is optional; a source timeout or a malformed value must
    # not prevent durable closure of correctly verified financial flows.
    try:
        async with db.begin_nested():
            await bank_crud.set_snapshot_statement_timeout(db)
            source = await bank_crud.read_snapshot_source(db)
            as_of = source["source_as_of"].astimezone(UTC)
            if not _near_boundary(as_of, boundary):
                return {}
            metrics = calculate_bank_metrics_snapshot(dict(source))
            return {
                "stock_as_of": as_of,
                "stock_exact_at_boundary": as_of == boundary,
                "stock_reserve_d8": metrics["reserve_efhc_d8"],
                "stock_users_main_d8": metrics["users_main_efhc_d8"],
                "stock_users_bonus_d8": metrics["users_bonus_efhc_d8"],
                "stock_circulation_d8": metrics["circulation_efhc_d8"],
                "stock_generated_kwh_d8": metrics["generated_kwh_d8"],
                "stock_pending_kwh_d8": metrics["pending_kwh_d8"],
            }
    except (SQLAlchemyError, ValueError, OverflowError):
        return {}


async def close_due_month(db: AsyncSession) -> MonthlyOutcome:
    """Caller owns transaction. Commit rows before publishing in-memory due."""
    lock = await crud.try_lock_and_clock(db)
    now = lock["as_of"].astimezone(UTC)
    if not lock["locked"]:
        return MonthlyOutcome("locked", now + _SAMPLE_WINDOW)
    current = _start(now.date())
    latest = await crud.latest_month(db)
    if latest is None:
        # Seed exactly once from the earliest retained economic record;
        # earlier history is explicitly unknown, never reconstructed.
        earliest = await crud.earliest_retained_economic_record(db)
        start = _start(earliest.astimezone(UTC).date()) if earliest else current
        end = _next_month(start)
        await crud.insert_open(
            db, month_start=start, period_end=end,
            tracking_started_at=now, history_start_at=earliest,
        )
        return MonthlyOutcome("initialized", _utc_boundary(end))
    if latest.state == "closed":
        # Also recover an old finalized row imported without its next
        # marker. No reaggregation or alteration of the finalized row.
        next_start = latest.period_end
        await crud.insert_open(
            db, month_start=next_start, period_end=_next_month(next_start),
            tracking_started_at=latest.tracking_started_at,
            history_start_at=latest.history_start_at,
        )
        return MonthlyOutcome("marker_recovered", _utc_boundary(_next_month(next_start)))
    lower = _utc_boundary(latest.month_start)
    upper = _utc_boundary(latest.period_end)
    if upper > now:
        return MonthlyOutcome("not_due", upper)

    row = await report_crud.read_monthly_economy_source(
        db, period_start=lower, period_end=upper
    )
    computed_at = row["as_of"].astimezone(UTC)
    missing_count = int(row["missing_proof_count"])
    unassigned_count = int(row["unassigned_confirmation_count"])
    # Replay-lock age is based on trusted chain operation, not settlement
    # month. Verified subtotals remain exact; this coverage flag prevents
    # treating an incomplete or expired proof set as a complete total.
    possibly_expired = (
        lower <= computed_at - timedelta(days=FINANCIAL_EXECUTION_DAYS)
        or missing_count > 0 or unassigned_count > 0
    )
    values: dict[str, Any] = {
        "state": "closed",
        "computed_at": computed_at,
        "external_proof_coverage": (
            "expired_possible" if possibly_expired else "retained_verified"
        ),
        "missing_proof_count": missing_count,
        "unassigned_confirmation_count": unassigned_count,
        "gram_paid_d9": _atomic(row["gram_paid"], 9),
        "gram_legacy_paid_d8": _atomic(row["gram_legacy"], 8),
        "usdt_paid_d6": (None if row["usdt_invalid_precision"]
                         else _atomic(row["usdt_paid"], 6)),
        "efhc_paid_d8": _atomic(row["efhc_paid"], 8),
        "gram_received_d8": _atomic(row["gram_received"], 8),
        "usdt_received_d8": _atomic(row["usdt_received"], 8),
        "efhc_received_d8": _atomic(row["efhc_received"], 8),
        "receipts_total_efhc_d8": _atomic(row["receipts_total"], 8),
        "vip_gram_paid_d9": _atomic(row["vip_gram"], 9),
        "vip_gram_legacy_paid_d8": _atomic(row["vip_gram_legacy"], 8),
        "vip_usdt_paid_d6": (None if row["vip_usdt_invalid_precision"]
                             else _atomic(row["vip_usdt"], 6)),
        "vip_efhc_paid_d8": _atomic(row["vip_efhc"], 8),
        "withdrawals_paid_d8": _atomic(row["paid_efhc"], 8),
        "generation_credited_d8": _atomic(row["generation_credited"], 8),
        "bonus_awarded_d8": _atomic(row["bonuses_awarded"], 8),
    }
    if _near_boundary(computed_at, upper):
        values["pending_held_as_of"] = computed_at
        values["sample_pending_held_d8"] = _atomic(
            row["pending_held_efhc"], 8
        )
        values.update(await _stock_sample(db, boundary=upper))
    await crud.finalize_open(db, month_start=latest.month_start, values=values)
    next_start = latest.period_end
    next_end = _next_month(next_start)
    await crud.insert_open(
        db, month_start=next_start, period_end=next_end,
        tracking_started_at=latest.tracking_started_at,
        history_start_at=latest.history_start_at,
    )
    # When a restart/recovery missed multiple months, only one bounded
    # interval is materialized per existing tick.
    return MonthlyOutcome("closed", _utc_boundary(next_end))


async def run_once() -> dict[str, Any]:
    global _next_due_at
    now = datetime.now(UTC)
    if not is_due(now):
        return {"status": "ok", "state": "not_due",
                "next_due_at": _next_due_at.isoformat()
                if _next_due_at is not None else now.isoformat()}
    async with db_session() as db:
        async with db.begin():
            result = await close_due_month(db)
    _next_due_at = result.next_due_at
    return {
        "status": "ok", "state": result.state,
        "next_due_at": result.next_due_at.isoformat(),
    }
