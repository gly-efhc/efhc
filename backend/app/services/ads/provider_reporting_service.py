(
    'Provider reporting only; never changes rewards, mediation, or '
    'pricing.'
)

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.core.database_core import db_session
from app.core.logging_core import get_logger
from app.crud import ads_provider_reporting_crud as crud
from app.integrations.ads.provider_reporting import (
    REPORTING_PROVIDERS,
    fetch_provider_report_once,
    reporting_ready,
)
from app.services.ads.config_service import load_provider_config
from app.services.ads.provider_registry import PRODUCTION_PROVIDER_CODES
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger("efhc.ads.provider_reporting")


def _money(value: Decimal) -> str:
    return format(
        value.quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP),
        "f",
    )


def report_display(
    days: int, impressions: int | None, revenue: Decimal | None
) -> dict[str, Any]:
    if not days or impressions is None or revenue is None:
        return {
            "days": 0,
            "impressions": None,
            "revenue_usd": None,
            "revenue_per_impression_usd": None,
        }
    return {
        "days": days,
        "impressions": impressions,
        "revenue_usd": _money(revenue),
        "revenue_per_impression_usd": _money(revenue / impressions)
        if impressions
        else None,
    }


async def provider_report_dashboard(
    db: AsyncSession,
    period: str,
    start: datetime,
    end: datetime,
) -> dict[str, Any]:
    # Provider reports are closed calendar days, not realtime trailing
    # hours.
    last = (
        end.date()
        if period == "custom"
        else end.date() - timedelta(days=1)
    )
    first = (
        start.date()
        if period == "custom"
        else last
        - timedelta(days={"24h": 0, "7d": 6, "30d": 29}[period])
    )
    rows = (
        await crud.read_provider_report_totals(db, first, last)
    ).all()
    grouped = {row.provider: row for row in rows}
    providers = []
    total_days, total_impressions, total_revenue = 0, 0, Decimal(0)
    contributing = 0
    for provider in PRODUCTION_PROVIDER_CODES:
        row = grouped.get(provider)
        if row is None:
            selected = lifetime = report_display(0, None, None)
        else:
            selected = report_display(
                int(row.days),
                int(row.impressions)
                if row.impressions is not None
                else None,
                row.revenue,
            )
            lifetime = report_display(
                int(row.lifetime_days),
                int(row.lifetime_impressions),
                row.lifetime_revenue,
            )
            if row.days and row.revenue is not None:
                contributing += 1
                total_days += int(row.days)
                total_impressions += int(row.impressions)
                total_revenue += row.revenue
        providers.append(
            {
                "provider": provider,
                "period": selected,
                "lifetime": lifetime,
                "supported": provider in REPORTING_PROVIDERS,
                "updated_at": row.updated_at.isoformat()
                if row is not None and row.updated_at
                else None,
            }
        )
    return {
        "from_date": first.isoformat(),
        "to_date": last.isoformat(),
        "contributing_providers": contributing,
        "overall": report_display(
            total_days, total_impressions, total_revenue
        ),
        "providers": providers,
    }


async def import_provider_reports(today: date) -> dict[str, int | str]:
    outcome: dict[str, int | str] = {}
    start, end = today - timedelta(days=7), today - timedelta(days=1)
    # Each network is independent. Do not hold a DB transaction during
    # HTTP.
    for name in REPORTING_PROVIDERS:
        try:
            async with db_session() as db:
                config = await load_provider_config(db, name)
                if not reporting_ready(
                    name, config.public, config.secret
                ):
                    outcome[name] = "not_configured"
                    continue
                if not await crud.claim_provider_report_day(
                    db, name, today
                ):
                    outcome[name] = "already_attempted"
                    continue
                await db.commit()
            rows = await fetch_provider_report_once(
                name, config.public, config.secret, start, end
            )
            async with db_session() as db:
                await crud.upsert_provider_report(db, name, rows)
                await db.commit()
            outcome[name] = len(rows)
        except Exception as exc:
            # Provider errors are independent; never log response, URL
            # or credentials.
            logger.warning(
                "ADS_PROVIDER_REPORT_FAILED provider=%s type=%s",
                name,
                type(exc).__name__,
            )
            outcome[name] = "unavailable"
    return outcome
