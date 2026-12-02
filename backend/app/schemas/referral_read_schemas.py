"""DTO contracts used by the corresponding public API."""
from __future__ import annotations

from pydantic import BaseModel, Field


class ReferralItemOut(BaseModel):
    child_global_id: str
    global_id: str
    username: str | None = None
    joined_at: str = Field(..., description="ISO8601 UTC")
    is_active: bool
    total_generated_kwh: str = Field(
        ...,
        description="Decimal d8 string",
    )
    panels_count: int
    invited_at: str = Field(..., description="ISO8601 UTC")
    activated_at: str | None = Field(None, description="ISO8601 UTC")


class ReferralsPageOut(BaseModel):
    items: list[ReferralItemOut]
    next_cursor: str | None = None


class ReferralCountersOut(BaseModel):
    total: int
    active: int
    inactive: int


class ReferralLevelStepOut(BaseModel):
    level: int
    required_active: int
    level_bonus: str
    direct_bonus_total: str
    cumulative_level_bonus: str
    cumulative_total_reward: str


class ReferralsStatsOut(BaseModel):
    bonus_balance: str
    referrals_bonus_total: str
    total_referrals: int
    active_referrals: int
    inactive_referrals: int
    level: int
    current_level_min: int
    next_level: int | None = None
    next_level_min: int | None = None
    refs_to_next: int
    progress: float
    unit_bonus_per_active: str
    max_active_for_unit_bonus: int
    bonus_asset: str = Field(
        ...,
        description="Canonical bonus asset: EFHCb",
    )
    full_cycle_direct_bonus: str
    full_cycle_level_bonus: str
    full_cycle_total_bonus: str
    level_steps: list[ReferralLevelStepOut]
    referral_code: str
    referral_link: str | None = None
