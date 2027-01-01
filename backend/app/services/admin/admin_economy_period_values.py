"""Read-only period metrics and exact decimal evidence."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from typing import Any

from app.crud.admin import admin_economy_report_crud as crud
from app.services.admin.admin_economy_report_service import (
    _decimal_string,
)
from app.services.bank_metrics_snapshot_service import INITIAL_SUPPLY_D8
from app.services.financial_retention_foundation_service import (
    FINANCIAL_EXECUTION_DAYS,
)
from sqlalchemy.ext.asyncio import AsyncSession

BANK_KEYS = ("bank_opening", "bank_credit", "bank_debit",
             "bank_closing")
STOCK_FIELDS = {
    "stock_reserve": "reserve_efhc_d8",
    "stock_users_main": "users_main_efhc_d8",
    "stock_users_bonus": "users_bonus_efhc_d8",
    "stock_circulation": "circulation_efhc_d8",
    "stock_generated_kwh": "generated_kwh_d8",
    "stock_pending_kwh": "pending_kwh_d8",
    "stock_actual_mass": "actual_mass_efhc_d8",
    "stock_panel_spent": "panel_spent_efhc_d8",
    "stock_converted_kwh": "converted_kwh_d8",
    "stock_new_obligations": "new_obligations_efhcm_d8",
    "stock_fixed_obligations": "fixed_obligations_efhcm_d8",
    "stock_integrity_delta": "integrity_delta_efhc_d8",
}
STOCK_KEYS = (*STOCK_FIELDS, "stock_pending_held")


def atomic_amount(value: Any) -> str | None:
    if value is None:
        return None
    with localcontext() as context:
        context.prec = 80
        return _decimal_string(Decimal(str(value)).scaleb(-8), 8)


def stock_values(row: Mapping[str, Any]) -> dict[str, str | None]:
    values = {key: atomic_amount(row.get(field))
              for key, field in STOCK_FIELDS.items()}
    pending = row.get("pending_held_efhc")
    values["stock_pending_held"] = (
        _decimal_string(pending, 8) if pending is not None else None
    )
    return values


def stock_derived(values: dict[str, str | None]) -> None:
    """Derive fields only from complete inputs in one actual sample."""
    with localcontext() as context:
        context.prec = 80
        for out, first, second, add in (
            ("stock_actual_mass", "stock_reserve",
             "stock_circulation", True),
            ("stock_converted_kwh", "stock_generated_kwh",
             "stock_pending_kwh", False),
            ("stock_new_obligations", "stock_generated_kwh",
             "stock_panel_spent", False),
        ):
            a, b = values.get(first), values.get(second)
            if (values.get(out) is None and a is not None and
                    b is not None):
                value = (Decimal(a) + Decimal(b) if add
                         else Decimal(a) - Decimal(b))
                values[out] = _decimal_string(value, 8)


async def bank_values(
    db: AsyncSession, *, start: datetime, end: datetime, now: datetime,
) -> dict[str, str | None]:
    unknown: dict[str, str | None] = dict.fromkeys(BANK_KEYS)
    if start >= end:
        return unknown
    row = await crud.read_period_bank_statement(
        db, period_start=start, period_end=end,
        retained_since=now - timedelta(days=FINANCIAL_EXECUTION_DAYS),
    )
    if row is None:
        return unknown
    with localcontext() as context:
        context.prec = 80
        credit = Decimal(str(row["credit"]))
        debit = Decimal(str(row["debit"]))
        closing = (Decimal(str(row["current_balance"]))
                   - Decimal(str(row["later_credit"]))
                   + Decimal(str(row["later_debit"])))
        opening = closing - credit + debit
        return {key: _decimal_string(value, 8)
                for key, value in zip(
                    BANK_KEYS, (opening, credit, debit, closing),
                    strict=True)}


def iso(value: datetime | None) -> str | None:
    return (value.astimezone(UTC).isoformat()
            if value is not None else None)

async def complete_retained_stock(
    db: AsyncSession, *, values: dict[str, str | None],
    observed_at: datetime, now: datetime,
) -> None:
    # Legacy sample: exact ledger components still available only during
    # the full retained lifetime. Fixed panel state cannot be recreated.
    row = await crud.read_retained_stock_components(
        db, observed_at=observed_at,
        retained_since=now - timedelta(days=FINANCIAL_EXECUTION_DAYS),
    )
    if row is None:
        stock_derived(values)
        return
    with localcontext() as context:
        context.prec = 80
        values["stock_panel_spent"] = _decimal_string(
            max(Decimal(0), Decimal(str(row["panel_spent"]))), 8)
        stock_derived(values)
        mass = values["stock_actual_mass"]
        if mass is not None:
            expected = (Decimal(INITIAL_SUPPLY_D8).scaleb(-8)
                        + Decimal(str(row["minted"]))
                        - Decimal(str(row["burned"])))
            values["stock_integrity_delta"] = _decimal_string(
                Decimal(mass) - expected, 8)
