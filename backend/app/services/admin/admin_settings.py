# backend/app/services/admin/admin_settings.py
"""Read-only projection of the immutable generation-rate canon."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.core.system_locks import get_rate_base_d8, get_rate_vip_d8
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession


class SystemSetting(BaseModel):
    key: str
    value: str
    updated_at: str | None = None


ALLOWED_SETTINGS: dict[str, str] = {
    "GEN_PER_SEC_BASE_KWH": (
        'Скорость генерации kWh/сек для обычных пользователей'
    ),
    "GEN_PER_SEC_VIP_KWH": "Скорость генерации kWh/сек для VIP",
}


def _read_canonical(key: str) -> SystemSetting:
    normalized = str(key or "").strip().upper()
    if normalized == "GEN_PER_SEC_BASE_KWH":
        value = get_rate_base_d8()
    elif normalized == "GEN_PER_SEC_VIP_KWH":
        value = get_rate_vip_d8()
    else:
        raise ValueError("Недопустимый ключ настройки")
    return SystemSetting(key=normalized, value=str(value))


class SettingsService:
    (
        'Generation rates can be read but never changed by Admin or '
        'database.'
    )

    @staticmethod
    async def get(db: AsyncSession, key: str) -> SystemSetting | None:
        return _read_canonical(key)

    @staticmethod
    async def mget(
        db: AsyncSession, keys: Sequence[str]
    ) -> list[SystemSetting]:
        return [
            _read_canonical(key)
            for key in keys
            if str(key or "").strip().upper() in ALLOWED_SETTINGS
        ]

    @staticmethod
    async def set(
        db: AsyncSession,
        key: str,
        value: Any,
        actor_global_id: int | None = None,
        admin_id: int | None = None,
    ) -> SystemSetting:
        raise ValueError("Ставки генерации неизменяемы")

    @staticmethod
    async def mset(
        db: AsyncSession,
        items: dict[str, Any],
        actor_global_id: int | None = None,
        admin_id: int | None = None,
    ) -> list[SystemSetting]:
        if not items:
            return []
        raise ValueError("Ставки генерации неизменяемы")
