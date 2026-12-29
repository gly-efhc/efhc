(
    'Authoritative provider-day records, separate from internal '
    'telemetry.'
)

from datetime import date

from app.contracts.ads_provider_contract import ProviderReportDay
from app.models.ads_models import AdProviderReport
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession


async def claim_provider_report_day(
    db: AsyncSession, provider: str, day: date
) -> bool:
    # One durable request claim per provider / current reporting day. A
    # crash
    # after claiming is recovered by the next seven-day report, not by
    # replay.
    result = await db.execute(
        text(
            
                'INSERT INTO efhc_core.app_settings (key,value) VALUES '
                '(:key,:day) ON CONFLICT (key) DO UPDATE SET '
                'value=EXCLUDED.value, updated_at=now() WHERE '
                'efhc_core.app_settings.value < EXCLUDED.value '
                'RETURNING key'
            
        ),
        {
            "key": f"ads.provider_report.last_attempt.{provider}",
            "day": day.isoformat(),
        },
    )
    return result.scalar_one_or_none() is not None


async def upsert_provider_report(
    db: AsyncSession,
    provider: str,
    rows: list[ProviderReportDay],
) -> None:
    if not rows:
        return
    statement = insert(AdProviderReport).values(
        [
            {
                "provider": provider,
                "metric_date": row.day,
                "impressions": row.impressions,
                "revenue_usd": row.revenue_usd,
            }
            for row in rows
        ]
    )
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=[
                AdProviderReport.provider,
                AdProviderReport.metric_date,
            ],
            set_={
                "impressions": statement.excluded.impressions,
                "revenue_usd": statement.excluded.revenue_usd,
                "updated_at": func.now(),
            },
        )
    )


async def read_provider_report_totals(
    db: AsyncSession, start: date, end: date
):
    inside = AdProviderReport.metric_date.between(start, end)
    return await db.execute(
        select(
            AdProviderReport.provider,
            func.count().label("lifetime_days"),
            func.sum(AdProviderReport.impressions).label(
                "lifetime_impressions"
            ),
            func.sum(AdProviderReport.revenue_usd).label(
                "lifetime_revenue"
            ),
            func.count().filter(inside).label("days"),
            func.sum(AdProviderReport.impressions)
            .filter(inside)
            .label("impressions"),
            func.sum(AdProviderReport.revenue_usd)
            .filter(inside)
            .label("revenue"),
            func.max(AdProviderReport.updated_at).label("updated_at"),
        ).group_by(AdProviderReport.provider)
    )
