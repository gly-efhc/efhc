"""DTO contracts used by the corresponding public API."""

from __future__ import annotations

from typing import Any

from app.schemas.id_schemas import ApiLifetimeId
from pydantic import BaseModel, ConfigDict, Field


class TaskItem(BaseModel):
    id: ApiLifetimeId
    code: str
    title: str
    description: str | None = None
    bonus_efhc: str
    is_active: bool
    kind: str | None = None
    meta: dict[str, Any] | None = None


class CursorPage(BaseModel):
    items: list[TaskItem]
    next_cursor: str | None = None
    etag: str | None = None


class UserTaskItem(BaseModel):
    id: ApiLifetimeId | None
    task_id: ApiLifetimeId
    status: str
    progress: dict[str, Any] | None = None
    bonus_efhc: str
    can_claim: bool
    next_available_at: str | None = None


class UserTasksPage(BaseModel):
    items: list[UserTaskItem]
    next_cursor: str | None = None
    etag: str | None = None


class ClaimIn(BaseModel):
    task_id: ApiLifetimeId = Field(
        ...,
        ge=1,
        description="ID задания для получения бонуса",
    )

    website_ticket: str | None = Field(
        default=None, min_length=1, max_length=2048
    )


class ClaimOut(BaseModel):
    ok: bool
    global_id: str
    task_id: ApiLifetimeId
    bonus_efhc: str
    bonus_balance: str
    main_balance: str
    detail: str = "ok"


class TaskEarningsOut(BaseModel):
    total_bonus_earned: str
    bonus_asset: str = "EFHCb"
    includes_ads: bool = True


class PartnerTaskStartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: ApiLifetimeId


class PartnerTaskStartOut(BaseModel):
    launch_url: str
    expires_at: int


class PartnerTaskCallbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attempt: str = Field(
        min_length=46,
        max_length=64,
        pattern=r"^a[1-9][0-9]{0,18}_[A-Za-z0-9_-]{43}$",
    )
    partner_id: str = Field(
        min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"
    )
    event: str = Field(pattern=r"^(open_webapp|start_bot)$")
    timestamp: int = Field(strict=True, ge=1, le=9_007_199_254_740_991)
    telegram_subject: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    signature: str = Field(pattern=r"^[0-9a-f]{128}$")


class PartnerTaskCallbackOut(BaseModel):
    ok: bool
    detail: str
