"""DTO contracts used by the corresponding public API."""
from __future__ import annotations

from pydantic import BaseModel, Field


class UserProfileOut(BaseModel):
    global_id: str | None = Field(
        None, description="Канонический global_id пользователя"
    )
    username: str | None = Field(
        None,
        description="Никнейм в Telegram (если есть)",
    )
    is_vip: bool = Field(
        ...,
        description="Флаг VIP статуса (по NFT)",
    )
    main_balance: str = Field(
        ...,
        description="Основной баланс EFHC (d8 строкой)",
    )
    bonus_balance: str = Field(
        ...,
        description="Бонусный баланс EFHC (d8 строкой)",
    )
    available_kwh: str = Field(
        ...,
        description="Доступная к обмену энергия (kWh)",
    )
    total_generated_kwh: str = Field(
        ...,
        description="Общая сгенерированная энергия (для рейтинга)",
    )
    gen_per_sec_base_kwh: str = Field(
        ...,
        description="Ставка без VIP, kWh/сек (канон)",
    )
    gen_per_sec_vip_kwh: str = Field(
        ...,
        description="Ставка VIP, kWh/сек (канон)",
    )


class PanelsSummaryOut(BaseModel):
    active_count: int
    total_generated_by_panels: str
    nearest_expire_at: str | None = None
