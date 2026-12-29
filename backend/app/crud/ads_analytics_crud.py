from __future__ import annotations

from datetime import datetime
from typing import Any

from app.models.ads_models import AdEvent, AdSession
from sqlalchemy import and_, case, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession


async def read_overall_ads(
    db: AsyncSession, start: datetime, end: datetime
):
    scope = and_(
        AdSession.started_at >= start,
        AdSession.started_at < end,
        AdSession.test_mode.is_(False),
    )
    return await db.execute(
        select(
            func.count(AdSession.session_id).label("requests"),
            func.count(AdSession.session_id)
            .filter(AdSession.shown_at.is_not(None))
            .label("impressions"),
            func.count(AdSession.session_id)
            .filter(AdSession.completed_at.is_not(None))
            .label("completed"),
            func.count(distinct(AdSession.global_id))
            .filter(AdSession.rewarded_at.is_not(None))
            .label("rewarded_users"),
            func.count(AdSession.session_id)
            .filter(AdSession.status == "no_fill")
            .label("no_fill"),
            func.count(AdSession.session_id)
            .filter(
                AdSession.status.in_(
                    ("failed", "fraud_rejected", "expired")
                )
            )
            .label("errors"),
            func.coalesce(func.sum(AdSession.fallback_count), 0).label(
                "fallback"
            ),
            func.coalesce(
                func.sum(
                    case(
                        (
                            AdSession.rewarded_at.is_not(None),
                            AdSession.reward_snapshot_efhcb,
                        ),
                        else_=0,
                    )
                ),
                0,
            ).label("distributed"),
            func.coalesce(
                func.sum(AdSession.estimated_revenue_usd), 0
            ).label("estimated"),
            func.coalesce(
                func.sum(AdSession.actual_revenue_usd), 0
            ).label("confirmed"),
        ).where(scope)
    )


async def read_provider_events(
    db: AsyncSession, start: datetime, end: datetime
):
    event_scope = and_(
        AdEvent.ts >= start,
        AdEvent.ts < end,
        AdEvent.provider.is_not(None),
        AdSession.test_mode.is_(False),
    )
    return await db.execute(
        select(
            AdEvent.provider.label("provider"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "ad_requested")
            .label("requests"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "provider_selected")
            .label("fills"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "impression")
            .label("impressions"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "completed")
            .label("completions"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "reward_credited")
            .label("rewards"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "valued")
            .label("valued"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "click")
            .label("clicks"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "no_fill")
            .label("no_fill"),
            func.count(AdEvent.id)
            .filter(
                AdEvent.event_type.in_(
                    (
                        "provider_error",
                        "timeout",
                        "preload_failed",
                        "fraud_rejected",
                    )
                )
            )
            .label("errors"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "fallback_in")
            .label("fallback_in"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "fallback_out")
            .label("fallback_out"),
        )
        .join(AdSession, AdSession.session_id == AdEvent.session_id)
        .where(event_scope)
        .group_by(AdEvent.provider)
    )


async def read_provider_revenue(
    db: AsyncSession, start: datetime, end: datetime
):
    scope = and_(
        AdSession.started_at >= start,
        AdSession.started_at < end,
        AdSession.test_mode.is_(False),
    )
    return await db.execute(
        select(
            AdSession.actual_provider.label("provider"),
            func.coalesce(
                func.sum(AdSession.estimated_revenue_usd), 0
            ).label("estimated"),
            func.coalesce(
                func.sum(AdSession.actual_revenue_usd), 0
            ).label("confirmed"),
        )
        .where(scope, AdSession.actual_provider.is_not(None))
        .group_by(AdSession.actual_provider)
    )


async def read_ads_dimension(
    db: AsyncSession,
    start: datetime,
    end: datetime,
    column: Any,
    name: str,
):
    scope = and_(
        AdSession.started_at >= start,
        AdSession.started_at < end,
        AdSession.test_mode.is_(False),
    )
    return await db.execute(
        select(
            column.label(name),
            func.count(AdSession.session_id).label("requests"),
            func.count(AdSession.session_id)
            .filter(AdSession.rewarded_at.is_not(None))
            .label("successful_views"),
            func.coalesce(
                func.sum(AdSession.estimated_revenue_usd), 0
            ).label("estimated"),
            func.coalesce(
                func.sum(AdSession.actual_revenue_usd), 0
            ).label("confirmed"),
        )
        .where(scope)
        .group_by(column)
    )


async def read_ads_tasks(
    db: AsyncSession, start: datetime, end: datetime
):
    scope = and_(
        AdSession.started_at >= start,
        AdSession.started_at < end,
        AdSession.test_mode.is_(False),
    )
    return await db.execute(
        select(
            AdSession.task_code,
            AdSession.primary_provider,
            AdSession.actual_provider,
            func.count(AdSession.session_id).label("completions"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            AdSession.rewarded_at.is_not(None),
                            AdSession.reward_snapshot_efhcb,
                        ),
                        else_=0,
                    )
                ),
                0,
            ).label("reward"),
            func.coalesce(
                func.sum(AdSession.estimated_revenue_usd), 0
            ).label("estimated"),
            func.coalesce(
                func.sum(AdSession.actual_revenue_usd), 0
            ).label("confirmed"),
            func.coalesce(func.sum(AdSession.fallback_count), 0).label(
                "fallback"
            ),
        )
        .where(scope, AdSession.completed_at.is_not(None))
        .group_by(
            AdSession.task_code,
            AdSession.primary_provider,
            AdSession.actual_provider,
        )
    )


async def read_ads_timeline(
    db: AsyncSession, start: datetime, end: datetime
):
    scope = and_(
        AdSession.started_at >= start,
        AdSession.started_at < end,
        AdSession.test_mode.is_(False),
    )
    day_bucket = func.date_trunc("day", AdSession.started_at)
    return await db.execute(
        select(
            day_bucket.label("bucket"),
            func.count(AdSession.session_id).label("requests"),
            func.count(AdSession.session_id)
            .filter(AdSession.rewarded_at.is_not(None))
            .label("rewarded_views"),
            func.count(AdSession.session_id)
            .filter(AdSession.status == "no_fill")
            .label("no_fill"),
            func.count(AdSession.session_id)
            .filter(
                AdSession.status.in_(
                    ("failed", "fraud_rejected", "expired")
                )
            )
            .label("errors"),
            func.coalesce(
                func.sum(AdSession.estimated_revenue_usd), 0
            ).label("estimated"),
            func.coalesce(
                func.sum(AdSession.actual_revenue_usd), 0
            ).label("confirmed"),
        )
        .where(scope)
        .group_by(day_bucket)
        .order_by(day_bucket)
    )


async def read_geo_provider_revenue(
    db: AsyncSession, start: datetime, end: datetime
):
    scope = and_(
        AdSession.started_at >= start,
        AdSession.started_at < end,
        AdSession.test_mode.is_(False),
    )
    return await db.execute(
        select(
            AdSession.country_code,
            AdSession.actual_provider,
            func.coalesce(
                func.sum(AdSession.actual_revenue_usd), 0
            ).label("confirmed"),
            func.coalesce(
                func.sum(AdSession.estimated_revenue_usd), 0
            ).label("estimated"),
        )
        .where(
            scope,
            AdSession.country_code.is_not(None),
            AdSession.actual_provider.is_not(None),
        )
        .group_by(AdSession.country_code, AdSession.actual_provider)
    )
