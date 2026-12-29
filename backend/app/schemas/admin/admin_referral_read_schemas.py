from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class SummaryItem(BaseModel):
    inviter_global_id: str = Field(
        ..., description="Canonical global_id инвайтера"
    )
    active_count: int = Field(..., ge=0, description="Активные")
    inactive_count: int = Field(..., ge=0, description="Неактивные")
    total_bonus_efhc: str = Field(..., description="Сумма бонусов d8")
    last_invited_at: datetime | None = Field(
        None, description="Последнее приглашение"
    )


class SummaryResponse(BaseModel):
    items: list[SummaryItem]
    next_cursor: str | None = None
