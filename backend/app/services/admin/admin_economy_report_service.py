"""Read-only verified economic flows; no balance or settlement writes."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from app.crud.admin import admin_economy_report_crud as crud
from app.schemas.admin.admin_economy_report_schemas import (
    AdminEconomyReportOut,
    EconomyBankStatement,
    EconomyBonuses,
    EconomyCurrency,
    EconomyGeneration,
    EconomyPeriod,
    EconomyReceipt,
    EconomySnapshot,
    EconomyVipIncome,
    EconomyWithdrawals,
)
from sqlalchemy.ext.asyncio import AsyncSession

_PERIOD_HOURS: dict[EconomyPeriod, int | None] = {
    "all": None, "24h": 24, "7d": 168, "30d": 720,
}


def _decimal_string(value: Any, decimals: int) -> str:
    """Exact decimal formatting; never round nonrepresentable evidence."""
    amount = Decimal(str(value))
    if not amount.is_finite():
        raise ValueError("ECONOMY_INVALID_AMOUNT")
    formatted = format(amount, f".{decimals}f")
    if Decimal(formatted) != amount:
        raise ValueError("ECONOMY_INVALID_PRECISION")
    return formatted


def _paid(value: Any, decimals: int) -> str | None:
    # A legacy USDT row may carry an unrepresentable D8 fraction.
    # Preserve its actual credit; never round its native proceeds.
    try:
        return _decimal_string(value, decimals)
    except ValueError:
        return None


def _snapshot_d8(value: Any) -> str | None:
    if value is None:
        return None
    return _decimal_string(Decimal(str(value)).scaleb(-8), 8)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


async def read_economy(
    db: AsyncSession, *, period: EconomyPeriod
) -> AdminEconomyReportOut:
    row = await crud.read_economy_source(db, hours=_PERIOD_HOURS[period])
    receipts: list[EconomyReceipt] = []
    vip_income: list[EconomyVipIncome] = []
    currencies: tuple[tuple[EconomyCurrency, str, int], ...] = (
        ("GRAM", "gram", 9),
        ("USDT", "usdt", 6),
        ("EFHC", "efhc", 8),
    )
    for currency, key, decimals in currencies:
        receipts.append(EconomyReceipt(
            currency=currency,
            paid=(None if currency == "USDT" and row["usdt_invalid_precision"]
                  else _paid(row[f"{key}_paid"], decimals)),
            legacy_gram_paid_d8=(
                _decimal_string(row["gram_legacy"], 8)
                if currency == "GRAM" else None
            ),
            efhc_received=_decimal_string(row[f"{key}_received"], 8),
        ))
        vip_income.append(EconomyVipIncome(
            currency=currency,
            paid=(None if currency == "USDT" and row["vip_usdt_invalid_precision"]
                  else _paid(row[f"vip_{key}"], decimals)),
            legacy_gram_paid_d8=(
                _decimal_string(row["vip_gram_legacy"], 8)
                if currency == "GRAM" else None
            ),
        ))
    # Opening is reconstructed from current bank balance and retained
    # single-sided bank entries, not a fabricated historical snapshot.
    closing = row["closing_efhc"]
    credit = Decimal(str(row["bank_credit_efhc"]))
    debit = Decimal(str(row["bank_debit_efhc"]))
    opening = (None if closing is None
               else Decimal(str(closing)) - credit + debit)
    return AdminEconomyReportOut(
        bank_statement=EconomyBankStatement(
            opening_efhc=(None if opening is None
                          else _decimal_string(opening, 8)),
            credit_efhc=_decimal_string(credit, 8),
            debit_efhc=_decimal_string(debit, 8),
            closing_efhc=(None if closing is None
                          else _decimal_string(closing, 8)),
        ),
        period=period,
        as_of=row["as_of"].astimezone(UTC).isoformat(),
        period_start=(None if period == "all"
                      else _iso(row["period_start"])),
        history_archived_through=_iso(row.get("history_archived_through")),
        receipts=receipts,
        receipts_total_efhc_received=_decimal_string(row["receipts_total"], 8),
        vip_income=vip_income,
        withdrawals=EconomyWithdrawals(
            paid_efhc=_decimal_string(row["paid_efhc"], 8),
            pending_held_efhc=_decimal_string(row["pending_held_efhc"], 8),
        ),
        generation=EconomyGeneration(
            credited_efhc=_decimal_string(row["generation_credited"], 8),
            generated_kwh_total=_snapshot_d8(row["generated_kwh_d8"]),
            pending_kwh=_snapshot_d8(row["pending_kwh_d8"]),
        ),
        bonuses=EconomyBonuses(
            awarded_efhcb=_decimal_string(row["bonuses_awarded"], 8),
            outstanding_efhcb=_snapshot_d8(row["users_bonus_efhc_d8"]),
        ),
        snapshot=EconomySnapshot(
            as_of=_iso(row["snapshot_as_of"]),
            bank_reserve_efhc=_snapshot_d8(row["reserve_efhc_d8"]),
            users_main_efhc=_snapshot_d8(row["users_main_efhc_d8"]),
            users_bonus_efhc=_snapshot_d8(row["users_bonus_efhc_d8"]),
            circulation_efhc=_snapshot_d8(row["circulation_efhc_d8"]),
            actual_mass_efhc=_snapshot_d8(row["actual_mass_efhc_d8"]),
            panel_spent_efhc=_snapshot_d8(row["panel_spent_efhc_d8"]),
            converted_kwh=_snapshot_d8(row["converted_kwh_d8"]),
            new_obligations_efhcm=_snapshot_d8(
                row["new_obligations_efhcm_d8"]
            ),
            fixed_obligations_efhcm=_snapshot_d8(
                row["fixed_obligations_efhcm_d8"]
            ),
            integrity_delta_efhc=_snapshot_d8(
                row["integrity_delta_efhc_d8"]
            ),
        ),
    )
