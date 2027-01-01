"""Protected monthly workbook projection; no historical recomputation."""
from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, localcontext
from typing import Any

from app.core.database_core import db_session
from app.crud.admin import admin_economy_report_crud as report_crud
from app.services.admin import (
    admin_economy_monthly_read_service as monthly_read,
)
from app.services.admin.admin_economy_report_service import (
    _decimal_string,
)
from app.services.financial_retention_foundation_service import (
    FINANCIAL_EXECUTION_DAYS,
)
from sqlalchemy.ext.asyncio import AsyncSession

# Stable IDs correspond exactly to the closed monthly read contract.
# Decimal text is exported without UI rounding or currency conversion.
_METRICS = (
    ("Входящие платежи", "Входящие GRAM", "gram_paid", "GRAM"),
    ("Входящие платежи", "Входящие GRAM (8 знаков)",
     "gram_legacy_paid", "GRAM"),
    ("Входящие платежи", "Входящие USDT", "usdt_paid", "USDT"),
    ("Входящие платежи", "Входящие EFHC", "efhc_paid", "EFHC"),
    ("Входящие платежи", "Зачислено за GRAM", "gram_received",
     "EFHCm"),
    ("Входящие платежи", "Зачислено за USDT", "usdt_received",
     "EFHCm"),
    ("Входящие платежи", "Зачислено за EFHC", "efhc_received",
     "EFHCm"),
    ("Входящие платежи", "Всего зачислено", "receipts_total",
     "EFHCm"),
    ("Продажа VIP NFT", "VIP NFT · GRAM", "vip_gram_paid",
     "GRAM"),
    ("Продажа VIP NFT", "VIP NFT · GRAM (8 знаков)",
     "vip_gram_legacy_paid", "GRAM"),
    ("Продажа VIP NFT", "VIP NFT · USDT", "vip_usdt_paid", "USDT"),
    ("Продажа VIP NFT", "VIP NFT · EFHC", "vip_efhc_paid", "EFHC"),
    ("Выплаты, обмен и бонусы", "Выплачено", "withdrawals_paid",
     "EFHC"),
    ("Выплаты, обмен и бонусы", "Зачислено за обмен энергии",
     "generation_credited", "EFHCm"),
    ("Выплаты, обмен и бонусы", "Начислено бонусов", "bonus_awarded",
     "EFHCb"),
    ("Остатки на границе периода", "Резерв Банка на границе периода",
     "stock_reserve", "EFHC"),
    ("Остатки на границе периода", "Основные балансы на границе периода",
     "stock_users_main", "EFHCm"),
    ("Остатки на границе периода",
     "Бонусные обязательства на границе периода", "stock_users_bonus",
     "EFHCb"),
    ("Остатки на границе периода", "В обороте на границе периода",
     "stock_circulation", "EFHC"),
    ("Остатки на границе периода", "Сгенерировано на границе периода",
     "stock_generated_kwh", "kWh"),
    ("Остатки на границе периода", "Энергия к обмену на границе периода",
     "stock_pending_kwh", "kWh"),
    ("Остатки на границе периода", "Ожидает выплаты на границе периода",
     "stock_pending_held", "EFHC"),
)
METRIC_SECTIONS = frozenset(item[0] for item in _METRICS)
_METRIC_IDS = frozenset(item[2] for item in _METRICS)
_YEARS = range(2026, 2030)


class MonthlyEconomyUnavailable(ValueError):
    """A verified period is not available for the selected month."""


@dataclass(frozen=True)
class ExportMonth:
    month_start: str
    period_end: str
    computed_at: str
    state: str
    coverage: str
    values: dict[str, str | None]


def _partial_values(row: Mapping[str, Any]) -> dict[str, str | None]:
    amounts = {
        "gram_paid": ("gram_paid", 9),
        "gram_legacy_paid": ("gram_legacy", 8),
        "usdt_paid": ("usdt_paid", 6),
        "efhc_paid": ("efhc_paid", 8),
        "gram_received": ("gram_received", 8),
        "usdt_received": ("usdt_received", 8),
        "efhc_received": ("efhc_received", 8),
        "receipts_total": ("receipts_total", 8),
        "vip_gram_paid": ("vip_gram", 9),
        "vip_gram_legacy_paid": ("vip_gram_legacy", 8),
        "vip_usdt_paid": ("vip_usdt", 6),
        "vip_efhc_paid": ("vip_efhc", 8),
        "withdrawals_paid": ("paid_efhc", 8),
        "generation_credited": ("generation_credited", 8),
        "bonus_awarded": ("bonuses_awarded", 8),
    }
    result: dict[str, str | None] = dict.fromkeys(_METRIC_IDS)
    for field, (key, decimals) in amounts.items():
        if key in {"usdt_paid", "vip_usdt"}:
            flag = "vip_usdt_invalid_precision" if key == "vip_usdt" \
                else "usdt_invalid_precision"
            if row[flag]:
                continue
        result[field] = _decimal_string(row[key], decimals)
    # The live query also has present-time stocks. No daily historical
    # stock snapshot exists, so every partial-period stock stays None.
    return result


async def read_export_month(
    db: AsyncSession, *, month_start: date, now: datetime,
) -> ExportMonth:
    now = now.astimezone(UTC)
    current = now.date().replace(day=1)
    if month_start.day != 1 or month_start > current:
        raise MonthlyEconomyUnavailable("ECONOMY_MONTH_NOT_AVAILABLE")
    if month_start < current:
        month = await monthly_read.read_closed_month(
            db, month_start=month_start,
        )
        if month is None or month.month_start != month_start.isoformat():
            raise MonthlyEconomyUnavailable("ECONOMY_MONTH_NOT_AVAILABLE")
        return ExportMonth(
            month_start=month.month_start, period_end=month.period_end,
            computed_at=month.computed_at, state="closed",
            coverage=month.external_proof_coverage,
            values=month.model_dump(include=set(_METRIC_IDS)),
        )
    # Only completed UTC days [month start, today's midnight).
    # No incomplete day and no persistent snapshot/ledger writes.
    if now.date() == month_start:
        raise MonthlyEconomyUnavailable("ECONOMY_MONTH_NO_COMPLETED_DAYS")
    lower = datetime.combine(month_start, time.min, tzinfo=UTC)
    upper = datetime.combine(now.date(), time.min, tzinfo=UTC)
    row = await report_crud.read_monthly_economy_source(
        db, period_start=lower, period_end=upper,
    )
    computed_at = row["as_of"].astimezone(UTC)
    if computed_at < upper:
        raise MonthlyEconomyUnavailable("ECONOMY_MONTH_NOT_AVAILABLE")
    incomplete = (
        lower <= computed_at - timedelta(days=FINANCIAL_EXECUTION_DAYS)
        or row["missing_proof_count"] > 0
        or row["unassigned_confirmation_count"] > 0
    )
    return ExportMonth(
        month_start=month_start.isoformat(),
        period_end=upper.date().isoformat(),
        computed_at=computed_at.isoformat(),
        state="partial",
        coverage="expired_possible" if incomplete else "retained_verified",
        values=_partial_values(row),
    )


async def economy_month_rows(
    month_start: date, *, now: datetime,
) -> AsyncIterator[list[Any]]:
    async with db_session() as db:
        report = await read_export_month(
            db, month_start=month_start, now=now,
        )
    # The workbook is intentionally a single sheet, divided by section.
    # All numeric strings are text to preserve exact D8/D9/D6 precision.
    metadata = (
        ("Месяц", report.month_start[:7]),
        ("Тип среза", "Закрытый месяц" if report.state == "closed"
         else "Только завершённые дни текущего месяца"),
        ("С (UTC, включая)", report.month_start),
        ("До (UTC, не включая)", report.period_end),
        ("Зафиксировано (UTC)", report.computed_at),
        ("Подтверждения", report.coverage),
        ("Полнота", "Только сохранённая подтверждённая история"),
        ("Значения", "Текстовые ячейки сохраняют исходную точность"),
    )
    for label, value in metadata:
        yield ["Отчёт", label, value, "", ""]
    for section, label, key, unit in _METRICS:
        amount = report.values[key]
        yield [section, label, amount if amount is not None else "—",
               unit, "Подтверждено" if amount is not None else "Нет данных"]

    # These current-dashboard values are NOT part of the monthly archive.
    # Never copy current bank data into a historical column.
    for label in (
        "Общая масса", "Новые обязательства",
        "Зафиксированные обязательства", "Отклонение денежной массы",
        "Потрачено на панели", "Обменено энергии",
        "Начальный остаток, кредит и дебет Банка",
        "Конечный остаток расчётной выписки",
    ):
        yield ["Вне месячного среза", label, "—", "", "Не сохранено"]


@dataclass(frozen=True)
class ExportYear:
    year: int
    period_start: str
    period_end: str
    expected_months: int
    periods: tuple[ExportMonth, ...]
    missing_months: tuple[str, ...]
    coverage: str
    values: dict[str, str | None]
    partial_fields: tuple[str, ...]


def _sum_exact(values: list[str]) -> str:
    numbers = [Decimal(value) for value in values]
    with localcontext() as context:
        context.prec = max(
            60, max(len(number.as_tuple().digits) for number in numbers)
            + 15,
        )
        return format(sum(numbers, Decimal(0)), "f")


async def read_export_year(
    db: AsyncSession, *, year: int, now: datetime,
) -> ExportYear:
    today = now.astimezone(UTC).date()
    if year not in _YEARS or year > today.year:
        raise MonthlyEconomyUnavailable("ECONOMY_YEAR_NOT_AVAILABLE")
    start = date(year, 1, 1)
    end = min(date(year + 1, 1, 1), today)
    starts = [
        date(year, month, 1) for month in range(1, 13)
        if date(year, month, 1) < end
    ]
    periods: list[ExportMonth] = []
    missing: list[str] = []
    for month in starts:
        try:
            periods.append(await read_export_month(
                db, month_start=month, now=now,
            ))
        except MonthlyEconomyUnavailable:
            missing.append(month.isoformat())
    incomplete = bool(missing) or any(
        item.coverage != "retained_verified" for item in periods
    )
    values: dict[str, str | None] = dict.fromkeys(_METRIC_IDS)
    partial_fields = []
    # Stocks are not flows. Only an exact final boundary is usable.
    boundary = next((
        item for item in reversed(periods)
        if item.period_end == end.isoformat()
    ), None)
    for key in sorted(_METRIC_IDS):
        if key.startswith("stock_"):
            values[key] = boundary.values[key] if boundary else None
            continue
        known = [
            value for item in periods
            if (value := item.values[key]) is not None
        ]
        if known:
            values[key] = _sum_exact(known)
        if incomplete or len(known) != len(starts):
            partial_fields.append(key)
    return ExportYear(
        year=year, period_start=start.isoformat(),
        period_end=end.isoformat(), expected_months=len(starts),
        periods=tuple(periods), missing_months=tuple(missing),
        coverage="expired_possible" if incomplete else "retained_verified",
        values=values, partial_fields=tuple(partial_fields),
    )


async def economy_year_rows(
    year: int, *, now: datetime,
) -> AsyncIterator[list[Any]]:
    async with db_session() as db:
        report = await read_export_year(db, year=year, now=now)
    if not report.periods:
        raise MonthlyEconomyUnavailable("ECONOMY_YEAR_NOT_AVAILABLE")
    for label, value in (
        ("Год", str(year)),
        ("С (UTC, включая)", report.period_start),
        ("До (UTC, не включая)", report.period_end),
        ("Периодов доступно", str(len(report.periods))),
        ("Периодов ожидается", str(report.expected_months)),
        ("Подтверждения", report.coverage),
        ("Значения", "Точные текстовые значения; "
         "остатки не суммируются"),
    ):
        yield ["Отчёт", label, value, "", ""]
    for section, label, key, unit in _METRICS:
        amount = report.values[key]
        status = (
            "Нет данных" if amount is None else
            "Подтверждённая сумма, неполная"
            if key in report.partial_fields else "Подтверждено"
        )
        yield [f"Год · {section}", label,
               amount if amount is not None else "—", unit, status]
    for month in report.missing_months:
        yield ["Нет данных", month[:7], "—", "", "Срез недоступен"]
    for item in report.periods:
        prefix = item.month_start[:7]
        yield [prefix, "До (UTC, не включая)", item.period_end,
               "", item.coverage]
        yield [prefix, "Зафиксировано (UTC)", item.computed_at,
               "", item.state]
        for section, label, key, unit in _METRICS:
            amount = item.values[key]
            yield [f"{prefix} · {section}", label,
                   amount if amount is not None else "—", unit,
                   ("Подтверждено" if amount is not None
                    else "Нет данных")]
    for label in (
        "Общая масса", "Новые обязательства",
        "Зафиксированные обязательства", "Отклонение денежной массы",
        "Потрачено на панели", "Обменено энергии",
        "Начальный остаток, кредит и дебет Банка",
        "Конечный остаток расчётной выписки",
    ):
        yield ["Вне годового среза", label, "—", "", "Не сохранено"]
