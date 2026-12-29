(
    'Canonical persistence helpers for bounded notification settings '
    'and reports.'
)

from __future__ import annotations

from datetime import datetime
from typing import cast

from app.identity.provider_registry import AuthProvider
from app.models.external_events_models import ProcessedExternalEvent
from app.models.identity_models import UserIdentity
from app.models.notification_models import (
    UserDailyReportState,
    UserNotificationPreference,
)
from app.models.user_models import User
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession


async def read_eligible_owner_batch(
    db: AsyncSession,
    *,
    period_end: datetime,
    after: int,
    limit: int,
    only_global_id: int | None = None,
) -> list[int]:
    if not 1 <= limit <= 1000:
        raise ValueError("invalid report batch limit")
    # No fan-out to absent/unsynchronized opt-in records. Provider
    # authority is
    # checked again under the preference lock before an individual
    # claim.
    verified_channel = (
        select(UserIdentity.id)
        .where(
            UserIdentity.global_id
            == UserNotificationPreference.global_id,
            UserIdentity.provider == AuthProvider.TELEGRAM.value,
            UserIdentity.provider_tenant == "default",
            UserIdentity.status == "active",
            UserIdentity.is_verified.is_(True),
            UserIdentity.verified_at.is_not(None),
        )
        .exists()
    )
    if only_global_id is not None and (
        type(only_global_id) is not int
        or not 1 <= only_global_id <= 9_999_999_999
    ):
        raise ValueError("invalid personal report Global ID")
    query = (
        select(UserNotificationPreference.global_id)
        .join(
            User, User.global_id == UserNotificationPreference.global_id
        )
        .outerjoin(
            UserDailyReportState,
            UserDailyReportState.global_id
            == UserNotificationPreference.global_id,
        )
        .where(
            UserNotificationPreference.global_id > after,
            UserNotificationPreference.enabled.is_(True),
            UserNotificationPreference.language.is_not(None),
            User.is_active.is_(True),
            User.created_at < period_end,
            verified_channel,
            or_(
                UserDailyReportState.claim_period_end.is_(None),
                UserDailyReportState.claim_period_end < period_end,
            ),
        )
        .order_by(UserNotificationPreference.global_id)
        .limit(limit)
    )
    if only_global_id is not None:
        query = query.where(
            UserNotificationPreference.global_id == only_global_id
        )
    result = await db.scalars(query)
    return list(result)


async def locked_preference(
    db: AsyncSession, global_id: int
) -> UserNotificationPreference | None:
    return await db.scalar(
        select(UserNotificationPreference)
        .where(UserNotificationPreference.global_id == global_id)
        .with_for_update()
    )


async def locked_report(
    db: AsyncSession, global_id: int
) -> UserDailyReportState | None:
    return await db.scalar(
        select(UserDailyReportState)
        .where(UserDailyReportState.global_id == global_id)
        .with_for_update()
    )


async def report_statement_timestamp(
    db: AsyncSession,
) -> datetime | None:
    return cast(
        datetime | None,
        await db.scalar(select(func.statement_timestamp())),
    )


def create_report_state(
    db: AsyncSession, *, global_id: int
) -> UserDailyReportState:
    state = UserDailyReportState(global_id=global_id)
    db.add(state)
    return state


async def insert_notification_preference_if_absent(
    db: AsyncSession,
    *,
    global_id: int,
    enabled: bool,
    language: str | None,
) -> int | None:
    return await db.scalar(
        insert(UserNotificationPreference)
        .values(
            global_id=global_id,
            enabled=enabled,
            language=language,
            revision=1,
        )
        .on_conflict_do_nothing(index_elements=["global_id"])
        .returning(UserNotificationPreference.global_id)
    )


async def read_notification_language(
    db: AsyncSession, *, global_id: int
) -> str | None:
    return await db.scalar(
        select(UserNotificationPreference.language).where(
            UserNotificationPreference.global_id == global_id
        )
    )


async def claim_owner_preview_request(
    db: AsyncSession, *, global_id: int, request_id: str
) -> bool:
    (
        'Deduplicate this external OWNER test instruction, not the '
        'daily report period.'
    )
    return (
        await db.scalar(
            insert(ProcessedExternalEvent)
            .values(
                provider="owner_test_preview",
                event_id=request_id,
                resolved_global_id=global_id,
            )
            .on_conflict_do_nothing(
                index_elements=["provider", "event_id"]
            )
            .returning(ProcessedExternalEvent.id)
        )
        is not None
    )
