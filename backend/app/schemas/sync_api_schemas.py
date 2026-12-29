from __future__ import annotations

from app.schemas.id_schemas import ApiLifetimeId
from app.schemas.notification_preferences_schemas import (
    NotificationPreferences,
)
from pydantic import BaseModel, Field


class ProfilePart(BaseModel):
    global_id: str
    username: str | None
    is_vip: bool
    has_activ: bool
    main_balance: str
    bonus_balance: str
    available_kwh: str
    total_generated_kwh: str
    gen_per_sec_base: str
    gen_per_sec_vip: str


class PanelsPart(BaseModel):
    active_count: int
    total_generated_by_panels: str
    nearest_expire_at: str | None = None


class ExchangePart(BaseModel):
    ok: bool
    available_kwh: str
    max_exchangeable_kwh: str
    rate_kwh_to_efhc: str
    detail: str


class SyncMeta(BaseModel):
    server_now_iso: str = Field(..., description="Время сервера")
    generation_checkpoint_at_iso: str | None = Field(
        None,
        description="Точная UTC-граница подтверждённого начисления kWh",
    )
    gen_per_sec_effective: str = Field(
        ...,
        description="Скорость генерации (кВт·ч/сек)",
    )
    next_scheduler_eta_sec: int = Field(
        ...,
        description="Секунд до следующего тика планировщика",
    )
    fallback_task_id: ApiLifetimeId | None = Field(
        None,
        description="Если догон не удался — id постановки в очередь",
    )


class PanelContinuation(BaseModel):
    panel_id: str
    generated_kwh: str
    remainder: int = Field(ge=0, lt=1000000)
    expires_at_us: str
    # Server-confirmed display continuation; None never gets VIP before
    # sync.
    vip_from_us: str | None = None


class GenerationContinuation(BaseModel):
    as_of_us: str
    exchanged_kwh_total: str
    active_panels: list[PanelContinuation]


class SyncSnapshotOut(BaseModel):
    profile: ProfilePart
    panels: PanelsPart
    exchange_preview: ExchangePart
    meta: SyncMeta
    generation_continuation: GenerationContinuation | None = None
    notification_preferences: NotificationPreferences | None = None
