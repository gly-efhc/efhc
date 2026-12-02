"""Суточная консолидация ADS telemetry и AUTO REVENUE OPTIMIZER.

Job не придумывает revenue внешних сетей. Он агрегирует только фактически
сохранённые ``ad_sessions``/``ad_events`` EFHC. Provider statistics API может
быть добавлен adapter-методом позже только по подтверждённому официальному
контракту конкретной сети.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from app.core.config_core import get_settings
from app.core.database_core import db_session
from app.core.logging_core import get_logger
from app.lib.time import utcnow
from app.services.ads.revenue_optimizer import (
    apply_revenue_recommendation,
)

logger = get_logger("efhc.scheduler.ads_revenue_importer")
settings = get_settings()


from app.services.scheduler_maintenance_service import aggregate_ads_day as _aggregate_day


async def run_once() -> dict[str, Any]:
    """Обновить сегодня/вчера и, при включённом режиме, применить optimizer."""
    today = utcnow().date()
    async with db_session() as db:
        yesterday_rows = await _aggregate_day(db, today - timedelta(days=1))
        today_rows = await _aggregate_day(db, today)
        optimizer_result: dict[str, Any] | None = None
        if bool(getattr(settings, "ADS_AUTO_REVENUE_OPTIMIZER", False)):
            optimizer_result = await apply_revenue_recommendation(db, period="30d", force=True)
        await db.commit()
    logger.info(
        "ads_revenue_importer: yesterday=%s today=%s optimizer=%s",
        yesterday_rows,
        today_rows,
        bool(optimizer_result),
    )
    return {
        "yesterday_rows": yesterday_rows,
        "today_rows": today_rows,
        "optimizer": optimizer_result,
    }


__all__ = ["run_once"]
