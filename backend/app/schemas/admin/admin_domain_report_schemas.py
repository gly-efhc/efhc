from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Bucket = Literal["hour", "day"]
Domain = Literal["users", "bank", "panels", "withdrawals", "deposits"]


class AdminDomainReportTrendPoint(BaseModel):
    bucket: str
    value: float


class AdminBankPolicyOut(BaseModel):
    system_entity: Literal["BANK_EFHC"] = "BANK_EFHC"
    balance_key: Literal["EFHC_MAIN"] = "EFHC_MAIN"
    initial_balance: str = "5000000.00000000"
    negative_balance_allowed: bool = True
    p2p_allowed: bool = False
    bank_global_id: None = None
    bank_tg_id: None = None
    user_owner: Literal["global_id"] = "global_id"



class AdminPayoutAnalyticsPoint(BaseModel):
    bucket: str
    amount_efhc: str = Field(pattern=r"^\d+\.\d{8}$")


class AdminPayoutAnalyticsOut(BaseModel):
    paid_total_efhc: str = Field(pattern=r"^\d+\.\d{8}$")
    pending_total_efhc: str = Field(pattern=r"^\d+\.\d{8}$")
    confirmed_paid_dynamics: list[AdminPayoutAnalyticsPoint]
    period_end: str


class AdminDomainReportOut(BaseModel):
    ok: bool = True
    data_kind: Literal["real_timeseries"] = "real_timeseries"
    synthetic: bool = False
    domain: Domain
    range_hours: int
    generated_at: str
    snapshot: dict[str, float] = Field(default_factory=dict)
    policy: AdminBankPolicyOut | None = None
    trend: list[AdminDomainReportTrendPoint] = Field(
        default_factory=list
    )
    empty_reason: str | None = None
    payout_analytics: AdminPayoutAnalyticsOut | None = None
