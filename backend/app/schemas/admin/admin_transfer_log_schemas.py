from __future__ import annotations

from typing import Any

from app.identity.api_contract import ApiExternalGlobalId
from app.schemas.id_schemas import ApiLifetimeId
from pydantic import BaseModel, Field


class TransferLogItem(BaseModel):
    id: ApiLifetimeId
    global_id: ApiExternalGlobalId | None
    system_entity: str | None
    amount: str
    direction: str
    balance_type: str
    reason: str
    idempotency_key: str
    meta: Any | None = None
    created_at: str


class TransferLogsOut(BaseModel):
    ok: bool = True
    items: list[TransferLogItem] = Field(default_factory=list)
    next_cursor: str | None = None
