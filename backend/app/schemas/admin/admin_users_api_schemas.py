from __future__ import annotations

from typing import Literal

from app.identity.api_contract import ApiExternalGlobalId
from app.schemas.ranks_schemas import RankAvatarOut
from pydantic import BaseModel, Field


class UserItem(BaseModel):
    global_id: ApiExternalGlobalId = Field(
        ...,
        description="global_id пользователя: десять ASCII-цифр",
    )
    username: str | None = None
    is_active: bool
    is_vip: bool
    ton_wallet: str | None = None
    main_balance: str
    bonus_balance: str
    available_kwh: str
    total_generated_kwh: str
    active_panels_count: int
    last_seen_at: str | None = None


class PublicSocialHandle(BaseModel):
    provider: Literal["telegram", "facebook", "discord", "github"]
    username: str


class UserDetail(UserItem):
    public_social_handles: list[PublicSocialHandle] = Field(
        default_factory=list
    )
    created_at: str
    updated_at: str
    vip_checked_at: str | None = None
    vip_since: str | None = None
    last_sync_at: str | None = None
    avatar: RankAvatarOut = Field(default_factory=RankAvatarOut)


class ProviderIdentityResolveOut(BaseModel):
    global_id: ApiExternalGlobalId


class _PatchVipIn(BaseModel):
    is_vip: bool


class _PatchActiveIn(BaseModel):
    is_active: bool


class VipNftCheckOut(BaseModel):
    ok: bool
    state: str
    global_id: str
    is_vip: bool
    has_admin_nft: bool
    message: str
    checked_at: str | None = None


class VipNftBatchOut(BaseModel):
    ok: bool
    checked: int
    changed: int
    failed: int
    message: str
