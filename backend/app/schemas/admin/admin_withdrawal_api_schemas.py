from __future__ import annotations

from pydantic import BaseModel, Field


class RejectIn(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)
    comment_override: str | None = Field(default=None, max_length=1500)
    comment_auto_translated: bool = False


class WithdrawRepairOut(BaseModel):
    ok: bool
    auto_fixed_hold: int
    auto_fixed_refund: int
