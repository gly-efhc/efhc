"""Read-only compatibility view and health statistics for panels."""

from __future__ import annotations

from datetime import datetime
from typing import Any, cast

from app.crud.admin import admin_panels_read_crud as crud
from app.lib.time import utcnow
from pydantic import BaseModel
from sqlalchemy.engine import Result
from sqlalchemy.ext.asyncio import AsyncSession


class PanelAdminError(Exception):
    """Базовая ошибка при админ - операциях с панелями."""


class PanelBrief(BaseModel):
    """Краткое описание панели для списка в админке."""

    id: int
    global_id: int
    is_active: bool
    activated_at: str | None
    expires_at: str | None
    archived_at: str | None = None
    # Compatibility-only API field: старая Admin DTO называла это
    # deactivated_at, хотя такого столбца никогда нет в canonical
    # schema.
    # Значение зеркалит archived_at; новый код использует archived_at.
    deactivated_at: str | None = None
    last_generated_at: str | None
    generated_kwh: str


class PanelsHealthSnapshot(BaseModel):
    """
    Health-сводка по панелям:
      • общее количество,
      • активные/истёкшие,
      • аномалии (для ИИ-диагностики).
    """

    total_panels: int
    active_panels: int
    expired_panels: int
    anomalous_last_gt_expiry: int
    anomalous_last_in_future: int
    anomalous_expired_but_active: int


# ----------------------------------------------------------------------
# Вспомогательные функции
# ----------------------------------------------------------------------


def _now_utc() -> datetime:
    """Return current UTC timestamp."""
    return cast(datetime, utcnow())


def _to_iso(value: object) -> str | None:
    """Return ISO string for datetime-like values."""
    if value is None:
        return None
    iso = getattr(value, "isoformat", None)
    return iso() if callable(iso) else None


async def _count_user_panels(db: AsyncSession, global_id: int) -> int:
    """Возвращает количество панелей пользователя (любых)."""
    r: Result = await crud.count_owner_panels(
        db,
        {"global_id": int(global_id)},
    )
    row = r.fetchone()
    return int(row.cnt or 0) if row else 0


async def _count_user_active_panels(
    db: AsyncSession,
    global_id: int,
    *,
    now: datetime,
) -> int:
    """Считать только фактически active и ещё не истёкшие панели."""
    r: Result = await crud.count_owner_active_panels(
        db,
        {"global_id": int(global_id), "now": now},
    )
    row = r.fetchone()
    return int(row.cnt or 0) if row else 0


async def _ensure_user_exists(db: AsyncSession, global_id: int) -> None:
    """Проверка существования пользователя (для дружелюбной ошибки)."""
    r: Result = await crud.read_panel_owner_exists(
        db,
        {"global_id": int(global_id)},
    )
    if not r.fetchone():
        raise PanelAdminError("Пользователь не найден")


# ----------------------------------------------------------------------
# AdminPanelsService — операции над панелями
# ----------------------------------------------------------------------


class AdminPanelsService:
    """Сервис административного управления Панелями."""

    # ---
    # ПРОСМОТР ПАНЕЛЕЙ ПОЛЬЗОВАТЕЛЯ
    # ---

    @staticmethod
    async def list_user_panels(
        db: AsyncSession,
        *,
        global_id: int,
        include_expired: bool = True,
    ) -> list[PanelBrief]:
        """
        Возвращает список панелей пользователя для админки.

        Параметры:
          • global_id — внутренний ID пользователя.
          • include_expired — если False, только активные панели.
        """
        await _ensure_user_exists(db, global_id)

        params: dict[str, Any] = {"global_id": int(global_id)}

        r: Result = await crud.read_owner_panel_list(
            db, include_expired, params
        )

        out: list[PanelBrief] = []
        for row in r.fetchall():
            activated_at = _to_iso(getattr(row, "activated_at", None))
            expires_at = _to_iso(getattr(row, "expires_at", None))
            archived_at = _to_iso(getattr(row, "archived_at", None))
            last_generated_at = _to_iso(
                getattr(row, "last_generated_at", None)
            )
            out.append(
                PanelBrief(
                    id=int(row.id),
                    global_id=int(row.global_id),
                    is_active=bool(row.is_active),
                    activated_at=activated_at,
                    expires_at=expires_at,
                    archived_at=archived_at,
                    deactivated_at=archived_at,
                    last_generated_at=last_generated_at,
                    generated_kwh=str(row.generated_kwh),
                )
            )
        return out

    # ---
    # HEALTH-ДИАГНОСТИКА ПАНЕЛЕЙ (ИИ-поддержка)
    # ---

    @staticmethod
    async def panels_health_snapshot(
        db: AsyncSession,
    ) -> PanelsHealthSnapshot:
        """
        Лёгкая health - диагностика таблицы panels:

          • total_panels          — всего панелей в системе;
          • active_panels         — is_active = TRUE;
          • expired_panels — is_active=FALSE или expires_at < NOW();
          • anomalous_last_gt_expiry
               — число панелей с last_generated_at > expires_at;
          • anomalous_last_in_future
               — количество панелей, где last_generated_at > NOW();
          • anomalous_expired_but_active
               — количество панелей, у которых is_active = TRUE,
                 но expires_at < NOW() (логическая аномалия).

        Функция не меняет данные. Пригодна для периодического
        мониторинга и отображения в админ - дэшборде.
        """
        _now_utc()

        # Общая статистика
        r1: Result = await crud.read_panels_health_totals(db)
        s1: Any = r1.fetchone() or {}
        total_panels = int(getattr(s1, "total_panels", 0) or 0)
        active_panels = int(getattr(s1, "active_panels", 0) or 0)

        # Истёкшие панели (по expires_at)
        r2: Result = await crud.count_expired_panels(db)
        s2: Any = r2.fetchone() or {}
        expired_panels = int(getattr(s2, "expired_panels", 0) or 0)

        # Аномалия: last_generated_at > expires_at
        r3: Result = await crud.count_last_generation_after_expiry(db)
        s3: Any = r3.fetchone() or {}
        anomalous_last_gt_expiry = int(getattr(s3, "cnt", 0) or 0)

        # Аномалия: last_generated_at в будущем
        r4: Result = await crud.count_last_generation_in_future(db)
        s4: Any = r4.fetchone() or {}
        anomalous_last_in_future = int(getattr(s4, "cnt", 0) or 0)

        # Аномалия: is_active = TRUE, но expires_at < NOW()
        r5: Result = await crud.count_expired_active_panels(db)
        s5: Any = r5.fetchone() or {}
        anomalous_expired_but_active = int(getattr(s5, "cnt", 0) or 0)

        return PanelsHealthSnapshot(
            total_panels=total_panels,
            active_panels=active_panels,
            expired_panels=expired_panels,
            anomalous_last_gt_expiry=anomalous_last_gt_expiry,
            anomalous_last_in_future=anomalous_last_in_future,
            anomalous_expired_but_active=anomalous_expired_but_active,
        )


__all__ = [
    "PanelAdminError",
    "PanelBrief",
    "PanelsHealthSnapshot",
    "AdminPanelsService",
]
