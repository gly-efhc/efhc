"""DTO contracts used by the corresponding public API."""
from __future__ import annotations

from pydantic import BaseModel, Field


class RankItemOut(BaseModel):
    global_id: str = Field(pattern=r"^[0-9]{10}$")
    username: str | None = None
    total_generated_kwh: str
    rank_pos: int
    is_vip: bool
    active_referrals: int | None = None


class MyPlusTopOut(BaseModel):
    snapshot_at: str
    me: RankItemOut
    top: list[RankItemOut]
    next_cursor: str | None


class TopPageOut(BaseModel):
    snapshot_at: str
    items: list[RankItemOut]
    next_cursor: str | None
