"""Read-only monthly archive projection; no history recompute."""
from __future__ import annotations

from datetime import UTC, date, datetime, time
from decimal import Decimal, localcontext
from typing import Literal

from app.crud.admin import admin_economy_monthly_crud as crud
from app.models.economy_monthly_snapshot_models import (
    EconomyMonthlySnapshot,
)
from app.schemas.admin.admin_economy_monthly_read_schemas import (
    AdminEconomyMonthlyOut,
    EconomyClosedMonth,
)
from sqlalchemy.ext.asyncio import AsyncSession


def _amount(value: Decimal | None, decimals: int) -> str | None:
    if value is None:
        return None
    with localcontext() as context:
        context.prec = max(60, len(value.as_tuple().digits) + decimals)
        return format(value.scaleb(-decimals), f".{decimals}f")


def _month(row: EconomyMonthlySnapshot) -> EconomyClosedMonth:
    if row.computed_at is None:
        raise ValueError("MONTHLY_CLOSED_WITHOUT_TIMESTAMP")
    boundary = datetime.combine(row.period_end, time.min, tzinfo=UTC)
    exact = row.stock_exact_at_boundary and row.stock_as_of == boundary
    coverage: Literal["retained_verified", "expired_possible"] = (
        "retained_verified"
        if row.external_proof_coverage == "retained_verified"
        else "expired_possible"
    )
    return EconomyClosedMonth(
        month_start=row.month_start.isoformat(),
        period_end=row.period_end.isoformat(),
        computed_at=row.computed_at.astimezone(UTC).isoformat(),
        external_proof_coverage=coverage,
        gram_paid=_amount(row.gram_paid_d9, 9),
        gram_legacy_paid=_amount(row.gram_legacy_paid_d8, 8),
        usdt_paid=_amount(row.usdt_paid_d6, 6),
        efhc_paid=_amount(row.efhc_paid_d8, 8),
        gram_received=_amount(row.gram_received_d8, 8),
        usdt_received=_amount(row.usdt_received_d8, 8),
        efhc_received=_amount(row.efhc_received_d8, 8),
        receipts_total=_amount(row.receipts_total_efhc_d8, 8),
        vip_gram_paid=_amount(row.vip_gram_paid_d9, 9),
        vip_gram_legacy_paid=_amount(row.vip_gram_legacy_paid_d8, 8),
        vip_usdt_paid=_amount(row.vip_usdt_paid_d6, 6),
        vip_efhc_paid=_amount(row.vip_efhc_paid_d8, 8),
        withdrawals_paid=_amount(row.withdrawals_paid_d8, 8),
        generation_credited=_amount(row.generation_credited_d8, 8),
        bonus_awarded=_amount(row.bonus_awarded_d8, 8),
        stock_reserve=(
            _amount(row.stock_reserve_d8, 8) if exact else None
        ),
        stock_users_main=(
            _amount(row.stock_users_main_d8, 8) if exact else None
        ),
        stock_users_bonus=(
            _amount(row.stock_users_bonus_d8, 8) if exact else None
        ),
        stock_circulation=(
            _amount(row.stock_circulation_d8, 8) if exact else None
        ),
        stock_generated_kwh=(
            _amount(row.stock_generated_kwh_d8, 8) if exact else None
        ),
        stock_pending_kwh=(
            _amount(row.stock_pending_kwh_d8, 8) if exact else None
        ),
        stock_pending_held=(
            _amount(row.sample_pending_held_d8, 8)
            if row.pending_held_as_of == boundary else None
        ),
    )


async def read_months(
    db: AsyncSession, *, before: date | None
) -> AdminEconomyMonthlyOut:
    page_size = 24
    rows = await crud.list_closed_months(
        db, before=before, limit=page_size + 1
    )
    page = rows[:page_size]
    return AdminEconomyMonthlyOut(
        months=[_month(row) for row in page],
        next_before=(page[-1].month_start.isoformat()
                     if len(rows) > page_size else None),
    )

async def read_closed_month(
    db: AsyncSession, *, month_start: date,
) -> EconomyClosedMonth | None:
    row = await crud.get_closed_month(db, month_start=month_start)
    return _month(row) if row is not None else None
