"""Owner-controlled daily-report rollout, preserving TEST gates."""

import os
from datetime import UTC, datetime

from app.core.config_core import get_settings
from app.core.daily_report_control import (
    DailyReportControl,
    enabled_for_period,
    next_period_end,
    parse_control,
)
from app.core.database_core import get_session_factory
from app.core.scheduler_config import (
    daily_delivery_allowed_for_period,
    daily_delivery_enabled,
    test_daily_delivery_start_period,
)
from app.crud import daily_report_control_crud as crud
from app.services.admin.admin_logging import AdminLogger
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession


async def read_control(db: AsyncSession) -> DailyReportControl:
    value = await crud.read_control_value(db)
    if value is None:
        return DailyReportControl(
            daily_delivery_enabled(), test_daily_delivery_start_period()
        )
    return parse_control(value)


async def configure_control(
    db: AsyncSession,
    *,
    enabled: bool,
    actor_global_id: int,
    admin_id: int,
) -> DailyReportControl:
    await crud.lock_control(db)
    previous = await read_control(db)
    if previous.enabled == enabled:
        return previous
    value = (
        next_period_end(datetime.now(UTC)).isoformat()
        if enabled
        else "off"
    )
    control = parse_control(value)
    await crud.store_control_value(db, value)
    await AdminLogger.write(
        db,
        actor_global_id=actor_global_id,
        admin_id=admin_id,
        action="daily_report_delivery_control",
        entity="system_setting",
        before={"enabled": previous.enabled},
        after={
            "enabled": control.enabled,
            "start_period": value if enabled else None,
        },
        required=True,
    )
    return control


async def mass_delivery_allowed(period_end: datetime) -> bool:
    """Explicit production policy or legacy strictly authorized TEST."""
    try:
        async with get_session_factory()() as db:
            raw = await crud.read_control_value(db)
    except (SQLAlchemyError, ValueError):
        return False
    if raw is None:
        return daily_delivery_allowed_for_period(period_end)
    policy = parse_control(raw)
    if not enabled_for_period(policy, period_end):
        return False
    # Only production may replace the historical ENV rollout gate.
    # TEST/other environments keep its original authorization.
    if (
        get_settings().env_normalized != "prod"
        or os.getenv("EFHC_DEMO_ENABLED", "").strip().lower()
        in {"1", "true", "yes", "on"}
    ):
        return daily_delivery_allowed_for_period(period_end)
    return True
