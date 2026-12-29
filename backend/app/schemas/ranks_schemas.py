"""DTO contracts used by the corresponding public API."""
from __future__ import annotations

from typing import Literal

from app.schemas.profile_avatar_api_schemas import AvatarCrop
from pydantic import BaseModel, Field


class RankAvatarOut(BaseModel):
    kind: Literal["system", "photo"] = "system"
    system_id: Literal["avatar-01", "avatar-02"] = "avatar-01"
    src: str | None = None
    crop: AvatarCrop | None = None


class RankItemOut(BaseModel):
    global_id: str = Field(pattern=r"^[0-9]{10}$")
    username: str | None = None
    total_generated_kwh: str
    rank_pos: int
    is_vip: bool
    active_referrals: int | None = None
    avatar: RankAvatarOut = Field(default_factory=RankAvatarOut)


class MyPlusTopOut(BaseModel):
    snapshot_at: str
    me: RankItemOut
    top: list[RankItemOut]
    next_cursor: str | None


class TopPageOut(BaseModel):
    snapshot_at: str
    items: list[RankItemOut]
    next_cursor: str | None
    previous_cursor: str | None = None
