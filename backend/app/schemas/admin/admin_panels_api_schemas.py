from __future__ import annotations

from app.identity.api_contract import ApiExternalGlobalId
from app.schemas.id_schemas import ApiLifetimeId
from app.schemas.panel_public_id import PanelPublicIdMixin
from pydantic import BaseModel, Field


class PanelItem(PanelPublicIdMixin):
    id: ApiLifetimeId
    global_id: ApiExternalGlobalId
    is_active: bool
    created_at: str
    activated_at: str | None = None
    expires_at: str | None = None
    archived_at: str | None = None
    last_generated_at: str | None = None
    base_gen_per_sec: str
    generated_kwh: str
    protectively_voided: bool = False
    remaining_seconds: int | None = None


class PanelsOut(BaseModel):
    ok: bool = True
    items: list[PanelItem] = Field(default_factory=list)
    next_cursor: str | None = None
