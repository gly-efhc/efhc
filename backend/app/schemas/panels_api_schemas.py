from __future__ import annotations

from app.schemas.id_schemas import ApiLifetimeId
from app.schemas.panel_public_id import PanelPublicIdMixin
from pydantic import BaseModel, Field


class PanelItemOut(PanelPublicIdMixin):
    id: ApiLifetimeId
    activated_at: str | None = None
    created_at: str | None = None
    expires_at: str | None = None
    archived_at: str | None = None
    remaining_seconds: int | None = None
    base_gen_per_sec: str
    generated_kwh: str
    is_active: bool


class PanelsListOut(BaseModel):
    items: list[PanelItemOut]
    next_cursor: str | None = Field(
        None,
        description="Курсор следующей страницы",
    )
    server_now_utc: str = Field(
        ...,
        description="SSOT UTC now (ISO 8601, tz-aware)",
    )


class PanelsSummaryOut(BaseModel):
    active_count: int
    total_generated_by_panels: str
    nearest_expire_at: str | None = None


class PanelOut(PanelPublicIdMixin):
    id: ApiLifetimeId
    activated_at: str
    expires_at: str


class BuyPanelOut(BaseModel):
    panel: PanelOut
    server_now_utc: str
