# backend/app/scheduler/ads_rotation.py
# ======================================================================
# Назначение кода:
# Планировочная задача ротации/валидации рекламных объявлений.
#
# Примечание:
# В каноне допускается, что ротатор — это «санитар»:
# • деактивирует объявления, у которых истёк ends_at,
# • активирует те, которые в окне (starts_at <= now <= ends_at).
#
# Конкретный алгоритм показа (рандом/вес/приоритет) реализуется в
# API/фронте.
# ======================================================================

from __future__ import annotations

from typing import Any

from app.core.database_core import db_session
from app.core.logging_core import get_logger
from app.services.scheduler_maintenance_service import rotate_ads

logger = get_logger("efhc.scheduler.ads_rotation")


async def run_once() -> dict[str, Any]:
    """Один проход обслуживания Ads."""
    async with db_session() as db:
        expired, activated = await rotate_ads(db)

        await db.commit()

    logger.info(
        "ads_rotation: expired=%s activated=%s",
        expired,
        activated,
    )
    return {
        "expired": expired,
        "activated": activated,
    }


__all__ = ["run_once"]
