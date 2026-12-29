# backend/app/scheduler/tasks_autorestart.py
# ======================================================================
# Назначение кода:
# Планировочная задача обслуживания системы заданий (Tasks).
#
# В данном проекте «autorestart» трактуется как обслуживание:
# • Очистка таблицы task_complete_lock от старых записей (ретеншен).
# • Снижение риска раздувания таблицы и ускорение запросов.
#
# Канон:
# • Время — триггер.
# • Никаких денег в планировщике. Денежные начисления в tasks_service.
# ======================================================================

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, cast

from app.core.database_core import db_session
from app.core.logging_core import get_logger
from app.core.scheduler_config import tasks_lock_retention_days
from app.lib.time import utcnow
from app.services.scheduler_maintenance_service import (
    delete_credited_task_locks,
)

logger = get_logger("efhc.scheduler.tasks")


def _utcnow() -> datetime:
    """Текущее время в UTC."""
    return cast(datetime, utcnow())


async def run_once() -> dict[str, Any]:
    """Один проход обслуживания таблиц Tasks."""
    # Ретеншен можно подкрутить через ENV
    retention_days = tasks_lock_retention_days()
    cutoff = _utcnow() - timedelta(days=retention_days)

    deleted = 0
    try:
        async with db_session() as db:
            deleted = await delete_credited_task_locks(db, cutoff)
            await db.commit()
    except Exception as e:
        logger.exception("tasks_autorestart: failed: %s", e)
        return {
            "ok": False,
            "deleted": deleted,
            "retention_days": retention_days,
            "error": str(e),
        }

    return {
        "ok": True,
        "deleted": deleted,
        "retention_days": retention_days,
    }


__all__ = ["run_once"]
