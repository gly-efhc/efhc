(
    'Суточная внутренняя ADS telemetry и отдельные отчёты рекламных '
    'сетей.'
)

from __future__ import annotations

from datetime import timedelta
from typing import Any

from app.core.config_core import get_settings
from app.core.database_core import db_session
from app.core.logging_core import get_logger
from app.lib.time import utcnow
from app.services.ads.provider_reporting_service import (
    import_provider_reports,
)
from app.services.ads.revenue_optimizer import (
    apply_revenue_recommendation,
)
from app.services.scheduler_maintenance_service import (
    aggregate_ads_day as _aggregate_day,
)

logger = get_logger("efhc.scheduler.ads_revenue_importer")
settings = get_settings()


async def run_once() -> dict[str, Any]:
    (
        'Обновить сегодня/вчера и, при включённом режиме, применить '
        'optimizer.'
    )
    today = utcnow().date()
    async with db_session() as db:
        yesterday_rows = await _aggregate_day(
            db, today - timedelta(days=1)
        )
        today_rows = await _aggregate_day(db, today)
        optimizer_result: dict[str, Any] | None = None
        if bool(getattr(settings, "ADS_AUTO_REVENUE_OPTIMIZER", False)):
            optimizer_result = await apply_revenue_recommendation(
                db, period="30d", force=True
            )
        await db.commit()
    provider_reports = await import_provider_reports(today)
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
        "provider_reports": provider_reports,
    }


__all__ = ["run_once"]
