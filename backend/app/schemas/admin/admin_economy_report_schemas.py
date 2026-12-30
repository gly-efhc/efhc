from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

EconomyPeriod = Literal["all", "24h", "7d", "30d"]
EconomyCurrency = Literal["GRAM", "USDT", "EFHC"]


class EconomyReceipt(BaseModel):
    currency: EconomyCurrency
    paid: str | None
    legacy_gram_paid_d8: str | None
    efhc_received: str | None


class EconomyVipIncome(BaseModel):
    currency: EconomyCurrency
    paid: str | None
    legacy_gram_paid_d8: str | None


class EconomyWithdrawals(BaseModel):
    paid_efhc: str
    pending_held_efhc: str


class EconomyGeneration(BaseModel):
    credited_efhc: str
    generated_kwh_total: str | None
    pending_kwh: str | None


class EconomyBonuses(BaseModel):
    awarded_efhcb: str
    outstanding_efhcb: str | None


class EconomySnapshot(BaseModel):
    as_of: str | None
    bank_reserve_efhc: str | None
    users_main_efhc: str | None
    users_bonus_efhc: str | None
    circulation_efhc: str | None


class AdminEconomyReportOut(BaseModel):
    period: EconomyPeriod
    as_of: str
    period_start: str | None
    history_scope: Literal["retained_verified"] = "retained_verified"
    history_archived_through: str | None = None
    receipts: list[EconomyReceipt]
    receipts_total_efhc_received: str | None
    vip_income: list[EconomyVipIncome]
    withdrawals: EconomyWithdrawals
    generation: EconomyGeneration
    bonuses: EconomyBonuses
    snapshot: EconomySnapshot
