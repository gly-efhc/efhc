"""Pure global daily-report rollout policy, no I/O."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

SETTING_KEY = "notifications.daily_report.start_period"


@dataclass(frozen=True)
class DailyReportControl:
    enabled: bool
    start_period: datetime | None = None


def next_period_end(now: datetime) -> datetime:
    """First strictly future 13:00 UTC boundary (never backfill)."""
    if now.utcoffset() is None:
        raise ValueError("Aware report clock required")
    utc = now.astimezone(UTC)
    boundary = datetime.combine(utc.date(), time(13), UTC)
    return boundary if utc < boundary else boundary + timedelta(days=1)


def parse_control(value: str) -> DailyReportControl:
    if value == "off":
        return DailyReportControl(False)
    try:
        start = datetime.fromisoformat(value)
        if (
            start.utcoffset() != timedelta(0)
            or start.time() != time(13)
            or start.tzinfo is None
        ):
            return DailyReportControl(False)
        return DailyReportControl(True, start.astimezone(UTC))
    except (TypeError, ValueError):
        return DailyReportControl(False)


def enabled_for_period(
    control: DailyReportControl, period_end: datetime
) -> bool:
    return (
        control.enabled
        and control.start_period is not None
        and period_end.utcoffset() is not None
        and period_end >= control.start_period
    )
