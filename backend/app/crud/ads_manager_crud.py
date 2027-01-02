from __future__ import annotations

from datetime import date, datetime

from app.models.ads_models import (
    AdDailyCounter,
    AdEvent,
    AdProviderClaim,
    AdProviderConfig,
    AdSession,
)
from app.models.tasks_models import Task
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Result
from sqlalchemy.ext.asyncio import AsyncSession


async def read_task_policy(db: AsyncSession, task_code: str):
    return await db.execute(
        select(Task).where(Task.code == str(task_code)).limit(1)
    )


async def find_provider_event(
    db: AsyncSession,
    event_provider: str | None,
    provider_event_id: str,
    event_type: str,
):
    return await db.execute(
        select(AdEvent.id)
        .where(
            AdEvent.provider == event_provider,
            AdEvent.provider_event_id == provider_event_id,
            AdEvent.event_type == str(event_type),
        )
        .limit(1)
    )


def append_event(db: AsyncSession, row: AdEvent) -> None:
    db.add(row)


async def insert_provider_claim(
    db: AsyncSession,
    provider: str,
    event_id: str,
    session_id: str,
    global_id: int,
):
    return await db.execute(
        pg_insert(AdProviderClaim)
        .values(
            provider=provider,
            provider_event_id=event_id,
            session_id=session_id,
            global_id=global_id,
        )
        .on_conflict_do_nothing(
            index_elements=["provider", "provider_event_id"]
        )
        .returning(AdProviderClaim.id)
    )


async def lock_provider_claim(
    db: AsyncSession, provider: str, event_id: str
):
    return await db.execute(
        select(AdProviderClaim)
        .where(
            AdProviderClaim.provider == provider,
            AdProviderClaim.provider_event_id == event_id,
        )
        .with_for_update()
    )


async def ensure_daily_counter(
    db: AsyncSession, gid_db: int, task_code: str, utc_day: date
):
    return await db.execute(
        pg_insert(AdDailyCounter)
        .values(
            global_id=gid_db,
            task_code=task_code,
            utc_date=utc_day,
            attempts=0,
            successful_views=0,
            rewards=0,
            reserved_rewards=0,
        )
        .on_conflict_do_nothing(
            index_elements=["global_id", "task_code", "utc_date"]
        )
    )


async def lock_daily_counter(
    db: AsyncSession, gid_db: int, task_code: str, utc_day: date
) -> Result[AdDailyCounter]:
    return await db.execute(
        select(AdDailyCounter)
        .where(
            AdDailyCounter.global_id == gid_db,
            AdDailyCounter.task_code == task_code,
            AdDailyCounter.utc_date == utc_day,
        )
        .with_for_update()
    )


async def count_technical_failures(
    db: AsyncSession,
    provider: str,
    since: datetime,
    failure_events: frozenset[str],
):
    return await db.execute(
        select(func.count(AdEvent.id)).where(
            AdEvent.provider == provider,
            AdEvent.event_type.in_(failure_events),
            AdEvent.ts >= since,
        )
    )


async def read_last_success(
    db: AsyncSession, provider: str, since: datetime
):
    return await db.execute(
        select(func.max(AdEvent.ts)).where(
            AdEvent.provider == provider,
            AdEvent.event_type.in_(
                (
                    "impression",
                    "completed",
                    "verified",
                    "reward_credited",
                )
            ),
            AdEvent.ts >= since,
        )
    )


async def read_provider_health_limited(db: AsyncSession, provider: str):
    return await db.execute(
        select(AdProviderConfig)
        .where(AdProviderConfig.code == provider)
        .limit(1)
    )


async def count_recent_sessions(
    db: AsyncSession, gid_db: int, since: datetime
):
    return await db.execute(
        select(func.count(AdSession.session_id)).where(
            AdSession.global_id == gid_db,
            AdSession.started_at >= since,
        )
    )


async def read_provider_health(db: AsyncSession, provider: str):
    return await db.execute(
        select(AdProviderConfig).where(
            AdProviderConfig.code == provider
        )
    )


def add_session(db: AsyncSession, row: AdSession) -> None:
    db.add(row)


async def lock_session(
    db: AsyncSession, session_id: str
) -> Result[AdSession]:
    return await db.execute(
        select(AdSession)
        .where(AdSession.session_id == str(session_id))
        .with_for_update()
    )


async def reserve_task_slot(db: AsyncSession, task_code: str):
    return await db.execute(
        update(Task)
        .where(
            Task.code == task_code,
            (Task.total_limit.is_(None))
            | (Task.performed_count < Task.total_limit),
        )
        .values(performed_count=Task.performed_count + 1)
        .returning(Task.performed_count)
    )


async def reserve_daily_slot(
    db: AsyncSession, counter_id: int, daily_limit: int
):
    return await db.execute(
        update(AdDailyCounter)
        .where(
            AdDailyCounter.id == counter_id,
            AdDailyCounter.reserved_rewards < int(daily_limit),
        )
        .values(reserved_rewards=AdDailyCounter.reserved_rewards + 1)
        .returning(AdDailyCounter.reserved_rewards)
    )


async def read_pending_reward_sessions(
    db: AsyncSession, safe_limit: int
):
    return await db.execute(
        select(AdSession.session_id)
        .where(
            AdSession.completed_at.is_not(None),
            AdSession.verified_at.is_not(None),
            AdSession.rewarded_at.is_(None),
            AdSession.test_mode.is_(False),
            AdSession.actual_provider != "builtin_timer",
            or_(
                AdSession.actual_provider != "adsgram",
                and_(
                    AdSession.status == "verified",
                    AdSession.reward_slot_reserved_at.is_not(None),
                    AdSession.task_slot_reserved_at.is_not(None),
                ),
            ),
        )
        .order_by(
            AdSession.completed_at.asc(), AdSession.session_id.asc()
        )
        .limit(safe_limit)
    )
