"""DTO contracts used by the corresponding public API."""
from __future__ import annotations

from typing import Any

from app.schemas.id_schemas import ApiLifetimeId
from pydantic import BaseModel, Field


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


    website_ticket: str | None = Field(default=None, min_length=1, max_length=2048)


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
