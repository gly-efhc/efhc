"""Bounded daily report claims; no financial mutation or automatic retries."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import FSInputFile
from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.daily_report import (
    DailyReportCard, DailyReportFacts, QualifiedMetric, render_daily_report,
)
from app.bot.keyboards import _webapp_url
from app.bot.referral_invites import INVITE_IMAGE
from app.core.database_core import get_session_factory
from app.core.logging_core import get_logger
from app.core.scheduler_config import daily_delivery_enabled
from app.crud.daily_reporting_projection import (
    PreparedDailyReport, VerifiedDailySources, prepare_daily_report, qualify_forward_boundary,
    read_daily_report_metrics, read_prior_verified_sources,
    read_verified_current_totals, referral_sources,
)
from app.crud.identity_owner_crud import read_active_owner_global_id
from app.crud.temporal_energy_projection import (
    ReportingBoundaryEvidence, read_reporting_boundary_evidence,
)
from app.identity.notification_channel import (
    NotificationChannelError, resolve_telegram_notification_channel,
)
from app.identity.provider_registry import AuthProvider
from app.models.identity_models import UserIdentity
from app.models.notification_models import (
    UserDailyReportState, UserNotificationPreference,
)
from app.models.user_models import User

logger = get_logger(__name__)
_BATCH = 200
_MAX_PER_TICK = 2500
_MAX_CONCURRENT = 8
# This is a conservative application-side pacing policy, not a Telegram quota.
_MIN_SEND_INTERVAL = 0.10
_SEND_TIMEOUT = 15.0


def latest_daily_period(now: datetime) -> tuple[datetime, datetime]:
    if now.utcoffset() is None:
        raise ValueError("Aware report clock required")
    utc = now.astimezone(UTC)
    end = datetime.combine(utc.date(), time(13), UTC)
    if utc < end:
        end -= timedelta(days=1)
    return end - timedelta(days=1), end


def report_facts(
    *, period_start: datetime, period_end: datetime, sources: VerifiedDailySources,
) -> DailyReportFacts:
    period = sources.generation_period
    total = sources.generation_total
    refs = sources.referrals
    return DailyReportFacts(
        period_start, period_end,
        QualifiedMetric(period.kwh, period.source_end, period.source_start)
        if period else QualifiedMetric(None),
        QualifiedMetric(total.kwh, total.as_of) if total else QualifiedMetric(None),
        QualifiedMetric(refs.active, refs.source_end) if refs else QualifiedMetric(None),
        QualifiedMetric(refs.inactive, refs.source_end) if refs else QualifiedMetric(None),
        QualifiedMetric(refs.total, refs.source_end) if refs else QualifiedMetric(None),
        QualifiedMetric(refs.newly_active, refs.source_end, refs.source_start)
        if refs else QualifiedMetric(None),
    )


async def read_eligible_owner_batch(
    db: AsyncSession, *, period_end: datetime, after: int,
) -> list[int]:
    # No fan-out to absent/unsynchronized opt-in records. Provider authority is
    # checked again under the preference lock before an individual claim.
    verified_channel = (
        select(UserIdentity.id)
        .where(
            UserIdentity.global_id == UserNotificationPreference.global_id,
            UserIdentity.provider == AuthProvider.TELEGRAM.value,
            UserIdentity.provider_tenant == "default",
            UserIdentity.status == "active",
            UserIdentity.is_verified.is_(True),
            UserIdentity.verified_at.is_not(None),
        )
        .exists()
    )
    result = await db.scalars(
        select(UserNotificationPreference.global_id)
        .join(User, User.global_id == UserNotificationPreference.global_id)
        .outerjoin(
            UserDailyReportState,
            UserDailyReportState.global_id == UserNotificationPreference.global_id,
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
        .limit(_BATCH)
    )
    return list(result)


@dataclass(frozen=True)
class DeliveryClaim:
    global_id: int
    chat_id: int
    period_end: datetime
    claimed_at: datetime
    card: DailyReportCard
    preference_revision: int


async def locked_preference(db: AsyncSession, global_id: int) -> UserNotificationPreference | None:
    return await db.scalar(
        select(UserNotificationPreference)
        .where(UserNotificationPreference.global_id == global_id)
        .with_for_update()
    )


async def locked_report(db: AsyncSession, global_id: int) -> UserDailyReportState | None:
    return await db.scalar(
        select(UserDailyReportState)
        .where(UserDailyReportState.global_id == global_id)
        .with_for_update()
    )


async def claim_report(
    db: AsyncSession, *, global_id: int, start: datetime, end: datetime,
    current: VerifiedDailySources, app_url: str,
    boundary: ReportingBoundaryEvidence | None = None,
) -> DeliveryClaim | None:
    """Caller commits this exact claim BEFORE any Telegram network call."""
    # A single preference row serializes concurrent claim creation for an
    # owner and coordinates preference mutations. Never use users.tg_id.
    preference = await locked_preference(db, global_id)
    if preference is None or not preference.enabled or preference.language is None:
        return None
    if await read_active_owner_global_id(db, gid=global_id) is None:
        return None
    try:
        channel = await resolve_telegram_notification_channel(db, global_id=global_id)
    except NotificationChannelError:
        return None
    if channel is None or not 0 < channel.tg_id < 2**63:
        return None
    state = await locked_report(db, global_id)
    if state is not None and state.claim_period_end is not None and state.claim_period_end >= end:
        return None
    observed_at = await db.scalar(select(func.statement_timestamp()))
    if observed_at is None or latest_daily_period(observed_at)[1] != end:
        return None
    forward = None
    if boundary is not None:
        try:
            forward = qualify_forward_boundary(
                state, evidence=boundary, global_id=global_id,
                period_start=start, period_end=end,
            )
        except ValueError:
            # A malformed historic checkpoint is not evidence of generation.
            # Still capture the independently verified new boundary when valid.
            try:
                forward = qualify_forward_boundary(
                    None, evidence=boundary, global_id=global_id,
                    period_start=start, period_end=end,
                )
            except ValueError:
                forward = None
        if forward is not None:
            current = replace(current, generation_period=forward.generation_period)
    report: PreparedDailyReport = prepare_daily_report(
        global_id=global_id, period_start=start, period_end=end,
        prepared_at=observed_at, current=current,
        prior=read_prior_verified_sources(state) if state else VerifiedDailySources(),
    )
    card = render_daily_report(
        report_facts(period_start=start, period_end=end, sources=report.sources),
        language=preference.language, enabled=preference.enabled,
        revision=preference.revision, photo=FSInputFile(INVITE_IMAGE), app_url=app_url,
    )
    if state is None:
        state = UserDailyReportState(global_id=global_id)
        db.add(state)
    for name, value in report.state_values().items():
        setattr(state, name, value)
    if forward is not None:
        state.baseline_at = forward.baseline_at
        state.baseline_total_kwh_d8 = forward.baseline_total_kwh_d8
        state.baseline_proof = forward.baseline_proof
    state.claim_period_end = end
    state.claimed_at = observed_at
    state.telegram_chat_id = channel.tg_id
    state.telegram_message_id = None
    state.delivery_status = "claimed"
    await db.flush()
    return DeliveryClaim(global_id, channel.tg_id, end, observed_at, card, preference.revision)


def _matches(state: UserDailyReportState | None, claim: DeliveryClaim) -> bool:
    return bool(
        state is not None and state.delivery_status == "claimed"
        and state.claim_period_end == claim.period_end
        and state.claimed_at == claim.claimed_at
        and state.telegram_chat_id == claim.chat_id
    )


async def claim_still_eligible(claim: DeliveryClaim) -> bool:
    """Recheck immediately before network I/O; never reassign a claimed chat."""
    async with get_session_factory().begin() as db:
        preference = await locked_preference(db, claim.global_id)
        state = await locked_report(db, claim.global_id)
        if not _matches(state, claim):
            return False
        assert state is not None
        still = bool(
            preference is not None and preference.enabled
            and preference.language is not None
            and preference.revision == claim.preference_revision
            and await read_active_owner_global_id(db, gid=claim.global_id) is not None
        )
        if still:
            try:
                channel = await resolve_telegram_notification_channel(db, global_id=claim.global_id)
            except NotificationChannelError:
                channel = None
            still = channel is not None and channel.tg_id == claim.chat_id
        if not still:
            state.delivery_status = "skipped"
        return still


async def finish_claim(claim: DeliveryClaim, status: str, message_id: int | None = None) -> None:
    if status not in {"sent", "failed", "unknown"}:
        raise ValueError("Invalid daily report result")
    if (status == "sent") != (type(message_id) is int and message_id > 0):
        raise ValueError("Invalid confirmed Telegram message id")
    async with get_session_factory().begin() as db:
        state = await locked_report(db, claim.global_id)
        if not _matches(state, claim):
            return
        assert state is not None
        state.delivery_status = status
        state.telegram_message_id = message_id


@dataclass
class DailyPhotoCache:
    """One bot-specific Telegram file ID, reused for this scheduler tick."""
    file_id: str | None = None


async def deliver_claim(
    bot: Bot, claim: DeliveryClaim, *, photo_cache: DailyPhotoCache,
    wait_send_slot: Callable[[], Awaitable[None]],
) -> str:
    """At most one send attempt; unknown/cancelled results never retry today."""
    if not daily_delivery_enabled() or not await claim_still_eligible(claim):
        return "skipped"
    # Limit actual send starts, not preceding database activity.
    await wait_send_slot()
    if not daily_delivery_enabled():
        return "skipped"
    cached_photo = photo_cache.file_id
    try:
        async with asyncio.timeout(_SEND_TIMEOUT):
            result = await bot.send_photo(
                chat_id=claim.chat_id, photo=cached_photo or claim.card.photo,
                caption=claim.card.caption, reply_markup=claim.card.reply_markup,
                parse_mode=None, protect_content=True,
            )
        if result.chat.id != claim.chat_id or result.message_id <= 0:
            await finish_claim(claim, "unknown")
            return "unknown"
        # Telegram returns reusable bot-specific media identifiers. Concurrent
        # first requests may upload once each; never store user-specific media.
        if result.photo and photo_cache.file_id is None:
            photo_cache.file_id = result.photo[-1].file_id
    except TelegramBadRequest:
        if cached_photo is not None and photo_cache.file_id == cached_photo:
            photo_cache.file_id = None
        await finish_claim(claim, "failed")
        return "failed"
    except TelegramForbiddenError:
        await finish_claim(claim, "failed")
        return "failed"
    except asyncio.CancelledError:
        # The committed claim remains terminal for this period if interrupted.
        raise
    except Exception:
        await finish_claim(claim, "unknown")
        return "unknown"
    await finish_claim(claim, "sent", result.message_id)
    return "sent"


async def run_daily_reports_once() -> dict[str, int | str]:
    """Scheduler tick: bounded reads and claims; never run before rollout."""
    if not daily_delivery_enabled():
        return {"status": "disabled"}
    from app.bot.bot import get_bot

    app_url = _webapp_url("/")
    if not app_url.startswith("https://") or not INVITE_IMAGE.is_file():
        return {"status": "configuration_unavailable"}
    bot = get_bot()
    start, end = latest_daily_period(datetime.now(UTC))
    counts = {"sent": 0, "failed": 0, "unknown": 0, "skipped": 0}
    after = 0
    processed = 0
    monotonic = asyncio.get_running_loop().time
    # Reserve time for current in-flight calls and the normal scheduler.
    deadline = monotonic() + 230.0
    slots = asyncio.Semaphore(_MAX_CONCURRENT)
    pace_lock = asyncio.Lock()
    next_send = monotonic()
    photo_cache = DailyPhotoCache()

    async def wait_send_slot() -> None:
        nonlocal next_send
        async with pace_lock:
            delay = max(0.0, next_send - monotonic())
            if delay:
                await asyncio.sleep(delay)
            next_send = monotonic() + _MIN_SEND_INTERVAL

    async def process_owner(
        gid: int, current: VerifiedDailySources,
        boundary: ReportingBoundaryEvidence | None,
    ) -> str:
        async with slots:
            if monotonic() >= deadline or not daily_delivery_enabled():
                return "not_processed"
            try:
                async with get_session_factory().begin() as db:
                    claim = await claim_report(
                        db, global_id=gid, start=start, end=end, app_url=app_url,
                        current=current, boundary=boundary,
                    )
                if claim is None:
                    return "skipped"
                return await deliver_claim(bot, claim, photo_cache=photo_cache, wait_send_slot=wait_send_slot)
            except (SQLAlchemyError, ValueError):
                return "skipped"

    while processed < _MAX_PER_TICK and monotonic() < deadline and daily_delivery_enabled():
        async with get_session_factory() as db:
            ids = await read_eligible_owner_batch(db, period_end=end, after=after)
        if not ids:
            break
        ids = ids[:_MAX_PER_TICK - processed]
        after = ids[-1]
        # Independent groups: an unavailable read does not destroy another
        # verified group. One bounded aggregate per source, no N fallback.
        try:
            async with get_session_factory() as db:
                refs = await read_daily_report_metrics(
                    db, global_ids=ids, period_start=start, period_end=end,
                )
        except (SQLAlchemyError, ValueError):
            logger.warning("Daily report referral source unavailable")
            refs = {}
        try:
            async with get_session_factory() as db:
                totals = await read_verified_current_totals(db, global_ids=ids)
        except (SQLAlchemyError, ValueError):
            logger.warning("Daily report total generation source unavailable")
            totals = {}
        try:
            async with get_session_factory() as db:
                boundaries = await read_reporting_boundary_evidence(
                    db, global_ids=ids, period_start=start, period_end=end,
                )
        except (SQLAlchemyError, ValueError):
            logger.warning("Daily report exact boundary unavailable")
            boundaries = {}
        outcomes = await asyncio.gather(*(
            process_owner(gid, VerifiedDailySources(
                generation_total=totals.get(gid),
                referrals=referral_sources(refs[gid]) if gid in refs else None,
            ), boundaries.get(gid)) for gid in ids
        ))
        for outcome in outcomes:
            if outcome != "not_processed":
                processed += 1
                counts[outcome] += 1
    return {"status": "complete", "processed": processed, **counts}
