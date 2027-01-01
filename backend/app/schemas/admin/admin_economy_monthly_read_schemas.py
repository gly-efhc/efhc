"""Public shape of immutable monthly economic evidence (ADMIN only)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class EconomyClosedMonth(BaseModel):
    month_start: str
    period_end: str
    computed_at: str
    external_proof_coverage: Literal[
        "retained_verified", "expired_possible"
    ]
    gram_paid: str | None
    gram_legacy_paid: str | None
    usdt_paid: str | None
    efhc_paid: str | None
    gram_received: str | None
    usdt_received: str | None
    efhc_received: str | None
    receipts_total: str | None
    vip_gram_paid: str | None
    vip_gram_legacy_paid: str | None
    vip_usdt_paid: str | None
    vip_efhc_paid: str | None
    withdrawals_paid: str | None
    generation_credited: str | None
    bonus_awarded: str | None
    stock_reserve: str | None
    stock_users_main: str | None
    stock_users_bonus: str | None
    stock_circulation: str | None
    stock_generated_kwh: str | None
    stock_pending_kwh: str | None
    stock_pending_held: str | None


class EconomyPeriodSlice(BaseModel):
    month_start: str
    period_end: str
    computed_at: str
    state: Literal["closed", "partial"]
    coverage: str
    values: dict[str, str | None]
    stock_as_of: str | None = None
    pending_as_of: str | None = None


class EconomyYearReport(BaseModel):
    year: int
    period_start: str
    period_end: str
    expected_months: int
    periods: list[EconomyPeriodSlice]
    missing_months: list[str]
    coverage: str
    values: dict[str, str | None]
    partial_fields: list[str]
    stock_as_of: str | None = None
    pending_as_of: str | None = None


class AdminEconomyMonthlyOut(BaseModel):
    months: list[EconomyClosedMonth]
    next_before: str | None
    year_report: EconomyYearReport | None = None
