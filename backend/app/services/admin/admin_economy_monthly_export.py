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
from app.crud.admin import admin_economy_monthly_crud as monthly_crud
from app.models.economy_monthly_snapshot_models import (
    EconomyDailySnapshot,
)
from app.crud.admin.admin_economy_daily_crud import read_days
from app.services.admin.admin_economy_daily_service import midnight
from app.services.admin.admin_economy_period_values import (
    BANK_KEYS, STOCK_KEYS, atomic_amount, bank_values,
    complete_retained_stock,
    iso, stock_derived, stock_values,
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
    ("Состояние экономики", "Резерв Банка",
     "stock_reserve", "EFHC"),
    ("Состояние экономики", "Основные балансы",
     "stock_users_main", "EFHCm"),
    ("Состояние экономики",
     "Бонусные обязательства", "stock_users_bonus",
     "EFHCb"),
    ("Состояние экономики", "В обороте",
     "stock_circulation", "EFHC"),
    ("Состояние экономики", "Сгенерировано",
     "stock_generated_kwh", "kWh"),
    ("Состояние экономики", "Энергия к обмену",
     "stock_pending_kwh", "kWh"),
    ("Состояние экономики", "Ожидает выплаты",
     "stock_pending_held", "EFHC"),
    ("Баланс и обязательства", "Общая масса", "stock_actual_mass", "EFHC"),
    ("Баланс и обязательства", "Новые обязательства",
     "stock_new_obligations", "EFHCm"),
    ("Баланс и обязательства", "Зафиксированные обязательства",
     "stock_fixed_obligations", "EFHCm"),
    ("Баланс и обязательства", "Отклонение денежной массы",
     "stock_integrity_delta", "EFHC"),
    ("Панели и энергия", "Потрачено на панели", "stock_panel_spent", "EFHC"),
    ("Панели и энергия", "Обменено энергии", "stock_converted_kwh", "kWh"),
    ("Движение Банка", "Начальный остаток (расчётный)", "bank_opening", "EFHC"),
    ("Движение Банка", "Кредит", "bank_credit", "EFHC"),
    ("Движение Банка", "Дебет", "bank_debit", "EFHC"),
    ("Движение Банка", "Конечный остаток", "bank_closing", "EFHC"),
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
    stock_as_of: str | None = None
    pending_as_of: str | None = None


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
    # Stocks are selected independently from actual dated observations.
    return result


def _daily_flows(
    days: list[EconomyDailySnapshot], *, start: date, end: date,
) -> tuple[dict[str, str | None], str, str] | None:
    rows = [item for item in days if start <= item.day_start < end]
    if len(rows) != (end-start).days or not rows or any(
            item.flows is None or item.computed_at is None for item in rows):
        return None
    values: dict[str, str | None] = {}
    for key in _METRIC_IDS - set(STOCK_KEYS) - set(BANK_KEYS):
        known = [value for item in rows
                 if (value := (item.flows or {}).get(key)) is not None]
        values[key] = _sum_exact(known) if len(known) == len(rows) else None
    coverage = ("retained_verified" if all(
        item.coverage == "retained_verified" for item in rows) else "expired_possible")
    computed_at = max(item.computed_at for item in rows
                      if item.computed_at is not None)
    return values, coverage, computed_at.isoformat()


def _daily_bank(
    days: list[EconomyDailySnapshot], *, start: date, end: date,
) -> dict[str, str | None] | None:
    rows = [item for item in days if start <= item.day_start < end]
    if len(rows) != (end-start).days or not rows:
        return None
    flows = [item.flows for item in rows]
    if any(item is None or any(item.get(key) is None for key in BANK_KEYS)
           for item in flows):
        return None
    confirmed = [item for item in flows if item is not None]
    if any(left["bank_closing"] != right["bank_opening"]
           for left, right in zip(confirmed[:-1], confirmed[1:], strict=True)):
        return None
    # All four values must exist per day before using an archived boundary.
    def total(key: str) -> str:
        return _sum_exact([value for item in confirmed
                           if (value := item.get(key)) is not None])
    return {
        "bank_opening": confirmed[0]["bank_opening"],
        "bank_credit": total("bank_credit"),
        "bank_debit": total("bank_debit"),
        "bank_closing": confirmed[-1]["bank_closing"],
    }


def _daily_stock(
    days: list[EconomyDailySnapshot], *, start: date, end: date,
) -> tuple[datetime | None, datetime | None, dict[str, str | None]]:
    latest = next((item for item in reversed(days)
                   if start <= item.day_start < end
                   and item.stock_as_of is not None and item.stocks is not None),
                  None)
    if latest is None:
        return None, None, {}
    return latest.stock_as_of, latest.pending_held_as_of, dict(latest.stocks or {})


async def _period_values(
    db: AsyncSession, *, values: dict[str, str | None], start: date,
    end: date, now: datetime, days: list[EconomyDailySnapshot],
    observed: datetime | None, pending: datetime | None,
    stock: dict[str, str | None],
) -> tuple[str | None, str | None]:
    archived_bank = _daily_bank(days, start=start, end=end)
    values.update(archived_bank if archived_bank is not None else
                  await bank_values(db, start=midnight(start), end=midnight(end),
                                    now=now))
    daily_at, daily_pending, daily_stock = _daily_stock(
        days, start=start, end=end + timedelta(days=int(start == now.date().replace(day=1))),
    )
    if daily_at is not None and (observed is None or daily_at > observed):
        observed, pending, stock = daily_at, daily_pending, daily_stock
    if observed is not None:
        values.update({key: stock.get(key) for key in STOCK_KEYS})
        stock_derived(values)
    return iso(observed), iso(pending)


async def read_export_month(
    db: AsyncSession, *, month_start: date, now: datetime,
    days: list[EconomyDailySnapshot] | None = None,
) -> ExportMonth:
    now = now.astimezone(UTC)
    current = now.date().replace(day=1)
    if month_start.day != 1 or month_start > current:
        raise MonthlyEconomyUnavailable("ECONOMY_MONTH_NOT_AVAILABLE")
    month_end = date(month_start.year + int(month_start.month == 12),
                     1 if month_start.month == 12 else month_start.month+1, 1)
    upper = min(month_end, now.date())
    if days is None:
        days = await read_days(db, start=month_start,
                              end=min(month_end, now.date()+timedelta(days=1)))
    lower_at, upper_at = midnight(month_start), midnight(upper)
    values: dict[str, str | None] = dict.fromkeys(_METRIC_IDS)
    observed: datetime | None = None
    pending: datetime | None = None
    stock: dict[str, str | None] = {}
    archived_flows = _daily_flows(days, start=month_start, end=upper)
    if month_start < current:
        month = await monthly_read.read_closed_month(db, month_start=month_start)
        if month is None or month.month_start != month_start.isoformat():
            if archived_flows is None:
                daily_at, _, _ = _daily_stock(days, start=month_start, end=upper)
                if daily_at is None:
                    raise MonthlyEconomyUnavailable("ECONOMY_MONTH_NOT_AVAILABLE")
                coverage, computed_at = "expired_possible", now.isoformat()
            else:
                archived, coverage, computed_at = archived_flows
                values.update(archived)
        else:
            values.update(month.model_dump(include=set(_METRIC_IDS)))
            computed_at, coverage = month.computed_at, month.external_proof_coverage
        raw = await monthly_crud.get_closed_month(db, month_start=month_start)
        if (raw is not None and raw.stock_as_of is not None and
                lower_at <= raw.stock_as_of <= upper_at+timedelta(seconds=600)):
            observed = raw.stock_as_of.astimezone(UTC)
            pending = raw.pending_held_as_of
            stock = {
                "stock_reserve": atomic_amount(raw.stock_reserve_d8),
                "stock_users_main": atomic_amount(raw.stock_users_main_d8),
                "stock_users_bonus": atomic_amount(raw.stock_users_bonus_d8),
                "stock_circulation": atomic_amount(raw.stock_circulation_d8),
                "stock_generated_kwh": atomic_amount(raw.stock_generated_kwh_d8),
                "stock_pending_kwh": atomic_amount(raw.stock_pending_kwh_d8),
                "stock_pending_held": atomic_amount(raw.sample_pending_held_d8),
            }
            await complete_retained_stock(db, values=stock, observed_at=observed,
                                          now=now)
        state = "closed"
    else:
        # A first day has no completed flows; current factual stock is useful.
        row = await report_crud.read_monthly_economy_source(
            db, period_start=upper_at if archived_flows is not None else lower_at,
            period_end=upper_at,
        )
        computed_at_dt = row["as_of"].astimezone(UTC)
        if computed_at_dt < upper_at:
            raise MonthlyEconomyUnavailable("ECONOMY_MONTH_NOT_AVAILABLE")
        if archived_flows is not None:
            values.update(archived_flows[0])
        elif upper > month_start:
            values.update(_partial_values(row))
        sample = row.get("snapshot_as_of")
        if sample is not None and month_start <= sample.date() <= now.date():
            observed = sample.astimezone(UTC)
            pending = computed_at_dt
            stock = stock_values(row)
        incomplete = (
            lower_at <= computed_at_dt - timedelta(days=FINANCIAL_EXECUTION_DAYS)
            or row["missing_proof_count"] > 0
            or row["unassigned_confirmation_count"] > 0
        )
        computed_at, state = computed_at_dt.isoformat(), "partial"
        coverage = (archived_flows[1] if archived_flows is not None else
                    "expired_possible" if incomplete else "retained_verified")
    stock_at, pending_at = await _period_values(
        db, values=values, start=month_start, end=upper, now=now, days=days,
        observed=observed, pending=pending, stock=stock,
    )
    return ExportMonth(month_start=month_start.isoformat(),
                       period_end=upper.isoformat(), computed_at=computed_at,
                       state=state, coverage=coverage, values=values,
                       stock_as_of=stock_at, pending_as_of=pending_at)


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
        ("Снимок Банка (UTC)", report.stock_as_of or "—"),
        ("Ожидает выплаты (UTC)", report.pending_as_of or "—"),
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
    stock_as_of: str | None = None
    pending_as_of: str | None = None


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
        if date(year, month, 1) <= end
    ]
    days = await read_days(db, start=start, end=min(
        date(year+1, 1, 1), today+timedelta(days=1)))
    periods: list[ExportMonth] = []
    missing: list[str] = []
    for month in starts:
        try:
            periods.append(await read_export_month(
                db, month_start=month, now=now, days=days,
            ))
        except MonthlyEconomyUnavailable:
            missing.append(month.isoformat())
    incomplete = bool(missing) or any(
        item.coverage != "retained_verified" for item in periods
    )
    values: dict[str, str | None] = dict.fromkeys(_METRIC_IDS)
    partial_fields = []
    latest = max((item for item in periods if item.stock_as_of is not None),
                 key=lambda item: item.stock_as_of or "", default=None)
    for key in sorted(_METRIC_IDS):
        if key.startswith("stock_"):
            values[key] = latest.values.get(key) if latest else None
            continue
        if key in BANK_KEYS:
            continue
        known = [
            value for item in periods
            if (value := item.values.get(key)) is not None
        ]
        if known:
            values[key] = _sum_exact(known)
        # The first day is intentionally without completed flows.
        expected_flows = sum(month < end for month in starts)
        if incomplete or len(known) != expected_flows:
            partial_fields.append(key)
    bank = _daily_bank(days, start=start, end=end)
    if bank is None:
        bank = await bank_values(db, start=midnight(start), end=midnight(end),
                                 now=now)
    if bank["bank_credit"] is None:
        # Only add confirmed amounts, never treat missing earlier days as zero.
        for key in ("bank_credit", "bank_debit"):
            known = [value for item in periods
                     if (value := item.values.get(key)) is not None]
            if known:
                bank[key] = _sum_exact(known)
                partial_fields.append(key)
    values.update(bank)
    return ExportYear(
        year=year, period_start=start.isoformat(),
        period_end=end.isoformat(), expected_months=len(starts),
        periods=tuple(periods), missing_months=tuple(missing),
        coverage="expired_possible" if incomplete else "retained_verified",
        values=values, partial_fields=tuple(partial_fields),
        stock_as_of=latest.stock_as_of if latest else None,
        pending_as_of=latest.pending_as_of if latest else None,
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
        ("Снимок Банка (UTC)", report.stock_as_of or "—"),
        ("Ожидает выплаты (UTC)", report.pending_as_of or "—"),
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
        yield [prefix, "Снимок Банка (UTC)", item.stock_as_of or "—", "", ""]
        yield [prefix, "Ожидает выплаты (UTC)", item.pending_as_of or "—", "", ""]
        for section, label, key, unit in _METRICS:
            amount = item.values[key]
            yield [f"{prefix} · {section}", label,
                   amount if amount is not None else "—", unit,
                   ("Подтверждено" if amount is not None
                    else "Нет данных")]
