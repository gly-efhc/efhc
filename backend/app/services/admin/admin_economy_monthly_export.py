"""Protected monthly workbook projection; no historical recomputation."""
from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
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
