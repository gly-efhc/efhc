(
    'Bounded daily report claims; no financial mutation or automatic '
    'retries.'
)

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
)
from aiogram.types import FSInputFile
from app.bot.daily_report import (
    DAILY_REPORT_ANIMATION,
    DailyReportCard,
    DailyReportFacts,
    QualifiedMetric,
    render_daily_report,
)
from app.bot.keyboards import _webapp_url
from app.core.database_core import get_session_factory
from app.core.logging_core import get_logger
from app.core.scheduler_config import (
    configured_test_preview_request,
    personal_test_owner_for_period,
)
from app.crud.daily_reporting_projection import (
    PreparedDailyReport,
    VerifiedDailySources,
    prepare_daily_report,
    qualify_forward_boundary,
    read_daily_report_metrics,
    read_prior_verified_sources,
    read_verified_current_totals,
    read_verified_interval_generation,
    referral_sources,
)
from app.crud.identity_owner_crud import read_active_owner_global_id
from app.crud.notification_crud import (
    claim_owner_preview_request,
    create_report_state,
    locked_preference,
    locked_report,
    read_eligible_owner_batch,
    report_statement_timestamp,
)
from app.crud.temporal_energy_projection import (
    ReportingBoundaryEvidence,
    read_reporting_boundary_evidence,
)
from app.identity.notification_channel import (
    NotificationChannelError,
    resolve_telegram_notification_channel,
)
from app.models.notification_models import (
    UserDailyReportState,
)
from app.services.daily_report_control import mass_delivery_allowed
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
_BATCH = 200
_MAX_PER_TICK = 2500
_MAX_CONCURRENT = 8
# This is a conservative application-side pacing policy, not a Telegram
# quota.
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


def configured_personal_test_owner(
    now: datetime | None = None,
) -> int | None:
    (
        'Return an explicitly authorized one-period TEST owner, or no '
        'target.'
    )
    _, end = latest_daily_period(now or datetime.now(UTC))
    return personal_test_owner_for_period(end)


async def _delivery_allowed(
    *, personal_test_owner: int | None, period_end: datetime
) -> bool:
    now = datetime.now(UTC)
    if latest_daily_period(now)[1] != period_end:
        return False
    if personal_test_owner is not None:
        return (
            configured_personal_test_owner(now) == personal_test_owner
        )
    return await mass_delivery_allowed(period_end)


def report_facts(
    *,
    period_start: datetime,
    period_end: datetime,
    sources: VerifiedDailySources,
) -> DailyReportFacts:
    period = sources.generation_period
    total = sources.generation_total
    refs = sources.referrals
    return DailyReportFacts(
        period_start,
        period_end,
        QualifiedMetric(
            period.kwh, period.source_end, period.source_start
        )
        if period
        else QualifiedMetric(None),
        QualifiedMetric(total.kwh, total.as_of)
        if total
        else QualifiedMetric(None),
        QualifiedMetric(refs.active, refs.source_end)
        if refs
        else QualifiedMetric(None),
        QualifiedMetric(refs.inactive, refs.source_end)
        if refs
        else QualifiedMetric(None),
        QualifiedMetric(refs.total, refs.source_end)
        if refs
        else QualifiedMetric(None),
        QualifiedMetric(
            refs.newly_active, refs.source_end, refs.source_start
        )
        if refs
        else QualifiedMetric(None),
    )


@dataclass(frozen=True)
class DeliveryClaim:
    global_id: int
    chat_id: int
    period_end: datetime
    claimed_at: datetime
    card: DailyReportCard
    preference_revision: int


async def claim_report(
    db: AsyncSession,
    *,
    global_id: int,
    start: datetime,
    end: datetime,
    current: VerifiedDailySources,
    app_url: str,
    boundary: ReportingBoundaryEvidence | None = None,
) -> DeliveryClaim | None:
    (
        'Caller commits this exact claim BEFORE any Telegram network '
        'call.'
    )
    # A single preference row serializes concurrent claim creation for
    # an
    # owner and coordinates preference mutations. Never use users.tg_id.
    preference = await locked_preference(db, global_id)
    if (
        preference is None
        or not preference.enabled
        or preference.language is None
    ):
        return None
    if await read_active_owner_global_id(db, gid=global_id) is None:
        return None
    try:
        channel = await resolve_telegram_notification_channel(
            db, global_id=global_id
        )
    except NotificationChannelError:
        return None
    if channel is None or not 0 < channel.tg_id < 2**63:
        return None
    state = await locked_report(db, global_id)
    if (
        state is not None
        and state.claim_period_end is not None
        and state.claim_period_end >= end
    ):
        return None
    observed_at = await report_statement_timestamp(db)
    if (
        observed_at is None
        or latest_daily_period(observed_at)[1] != end
    ):
        return None
    forward = None
    if boundary is not None:
        try:
            forward = qualify_forward_boundary(
                state,
                evidence=boundary,
                global_id=global_id,
                period_start=start,
                period_end=end,
            )
        except ValueError:
            # A malformed historic checkpoint is not evidence of
            # generation.
            # Still capture the independently verified new boundary when
            # valid.
            try:
                forward = qualify_forward_boundary(
                    None,
                    evidence=boundary,
                    global_id=global_id,
                    period_start=start,
                    period_end=end,
                )
            except ValueError:
                forward = None
        if forward is not None:
            current = replace(
                current,
                generation_period=current.generation_period
                or forward.generation_period,
            )
    report: PreparedDailyReport = prepare_daily_report(
        global_id=global_id,
        period_start=start,
        period_end=end,
        prepared_at=observed_at,
        current=current,
        prior=read_prior_verified_sources(state)
        if state
        else VerifiedDailySources(),
    )
    card = render_daily_report(
        report_facts(
            period_start=start, period_end=end, sources=report.sources
        ),
        language=preference.language,
        enabled=preference.enabled,
        revision=preference.revision,
        animation=FSInputFile(DAILY_REPORT_ANIMATION),
        app_url=app_url,
    )
    if state is None:
        state = create_report_state(db, global_id=global_id)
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
    return DeliveryClaim(
        global_id,
        channel.tg_id,
        end,
        observed_at,
        card,
        preference.revision,
    )


def _matches(
    state: UserDailyReportState | None, claim: DeliveryClaim
) -> bool:
    return bool(
        state is not None
        and state.delivery_status == "claimed"
        and state.claim_period_end == claim.period_end
        and state.claimed_at == claim.claimed_at
        and state.telegram_chat_id == claim.chat_id
    )


async def claim_still_eligible(claim: DeliveryClaim) -> bool:
    (
        'Recheck immediately before network I/O; never reassign a '
        'claimed chat.'
    )
    async with get_session_factory().begin() as db:
        preference = await locked_preference(db, claim.global_id)
        state = await locked_report(db, claim.global_id)
        if not _matches(state, claim):
            return False
        assert state is not None
        still = bool(
            preference is not None
            and preference.enabled
            and preference.language is not None
            and preference.revision == claim.preference_revision
            and await read_active_owner_global_id(
                db, gid=claim.global_id
            )
            is not None
        )
        if still:
            try:
                channel = await resolve_telegram_notification_channel(
                    db, global_id=claim.global_id
                )
            except NotificationChannelError:
                channel = None
            still = (
                channel is not None and channel.tg_id == claim.chat_id
            )
        if not still:
            state.delivery_status = "skipped"
        return still


async def finish_claim(
    claim: DeliveryClaim, status: str, message_id: int | None = None
) -> None:
    if status not in {"sent", "failed", "unknown"}:
        raise ValueError("Invalid daily report result")
    if (status == "sent") != (
        type(message_id) is int and message_id > 0
    ):
        raise ValueError("Invalid confirmed Telegram message id")
    async with get_session_factory().begin() as db:
        state = await locked_report(db, claim.global_id)
        if not _matches(state, claim):
            return
        assert state is not None
        state.delivery_status = status
        state.telegram_message_id = message_id


@dataclass
class DailyAnimationCache:
    (
        'One bot-specific Telegram file ID, reused for this scheduler '
        'tick.'
    )

    file_id: str | None = None


async def deliver_claim(
    bot: Bot,
    claim: DeliveryClaim,
    *,
    animation_cache: DailyAnimationCache,
    wait_send_slot: Callable[[], Awaitable[None]],
    personal_test: bool = False,
) -> str:
    (
        'At most one send attempt; unknown/cancelled results never '
        'retry today.'
    )
    owner = claim.global_id if personal_test else None
    if not await _delivery_allowed(
        personal_test_owner=owner, period_end=claim.period_end
    ):
        return "skipped"
    if not await claim_still_eligible(claim):
        return "skipped"
    # Limit actual send starts, not preceding database activity.
    await wait_send_slot()
    if not await _delivery_allowed(
        personal_test_owner=owner, period_end=claim.period_end
    ):
        return "skipped"
    cached_animation = animation_cache.file_id
    try:
        async with asyncio.timeout(_SEND_TIMEOUT):
            result = await bot.send_animation(
                chat_id=claim.chat_id,
                animation=cached_animation or claim.card.animation,
                caption=claim.card.caption,
                reply_markup=claim.card.reply_markup,
                parse_mode=None,
                protect_content=True,
            )
        if result.chat.id != claim.chat_id or result.message_id <= 0:
            await finish_claim(claim, "unknown")
            return "unknown"
        # Telegram returns reusable bot-specific media identifiers.
        # Concurrent
        # first requests may upload once each; never store user-specific
        # media.
        if result.animation and animation_cache.file_id is None:
            animation_cache.file_id = result.animation.file_id
    except TelegramBadRequest:
        if (
            cached_animation is not None
            and animation_cache.file_id == cached_animation
        ):
            animation_cache.file_id = None
        await finish_claim(claim, "failed")
        return "failed"
    except TelegramForbiddenError:
        await finish_claim(claim, "failed")
        return "failed"
    except asyncio.CancelledError:
        # The committed claim remains terminal for this period if
        # interrupted.
        raise
    except Exception:
        await finish_claim(claim, "unknown")
        return "unknown"
    await finish_claim(claim, "sent", result.message_id)
    return "sent"


async def run_daily_reports_once(
    *,
    personal_test_owner: int | None = None,
) -> dict[str, int | str]:
    (
        'Bounded tick, or explicit one-owner TEST with the mass gate '
        'still OFF.'
    )
    start, end = latest_daily_period(datetime.now(UTC))

    async def allowed() -> bool:
        return await _delivery_allowed(
            personal_test_owner=personal_test_owner, period_end=end
        )

    if not await allowed():
        return {"status": "disabled"}
    from app.bot.bot import get_bot

    app_url = _webapp_url("/")
    if (
        not app_url.startswith("https://")
        or not DAILY_REPORT_ANIMATION.is_file()
    ):
        return {"status": "configuration_unavailable"}
    bot = get_bot()
    counts = {"sent": 0, "failed": 0, "unknown": 0, "skipped": 0}
    after = 0
    processed = 0
    monotonic = asyncio.get_running_loop().time
    # Reserve time for current in-flight calls and the normal scheduler.
    deadline = monotonic() + 230.0
    slots = asyncio.Semaphore(_MAX_CONCURRENT)
    pace_lock = asyncio.Lock()
    next_send = monotonic()
    animation_cache = DailyAnimationCache()

    async def wait_send_slot() -> None:
        nonlocal next_send
        async with pace_lock:
            delay = max(0.0, next_send - monotonic())
            if delay:
                await asyncio.sleep(delay)
            next_send = monotonic() + _MIN_SEND_INTERVAL

    async def process_owner(
        gid: int,
        current: VerifiedDailySources,
        boundary: ReportingBoundaryEvidence | None,
    ) -> str:
        async with slots:
            if (
                monotonic() >= deadline
                or latest_daily_period(datetime.now(UTC))[1] != end
            ):
                return "not_processed"
            if (
                personal_test_owner is not None
                and gid != personal_test_owner
            ):
                return "not_processed"
            try:
                async with get_session_factory().begin() as db:
                    claim = await claim_report(
                        db,
                        global_id=gid,
                        start=start,
                        end=end,
                        app_url=app_url,
                        current=current,
                        boundary=boundary,
                    )
                if claim is None:
                    return "skipped"
                if personal_test_owner is not None:
                    return await deliver_claim(
                        bot,
                        claim,
                        animation_cache=animation_cache,
                        wait_send_slot=wait_send_slot,
                        personal_test=True,
                    )
                return await deliver_claim(
                    bot,
                    claim,
                    animation_cache=animation_cache,
                    wait_send_slot=wait_send_slot,
                )
            except (SQLAlchemyError, ValueError):
                return "skipped"

    while (
        processed < _MAX_PER_TICK
        and monotonic() < deadline
        and await allowed()
    ):
        async with get_session_factory()() as db:
            if personal_test_owner is None:
                ids = await read_eligible_owner_batch(
                    db, period_end=end, after=after, limit=_BATCH
                )
            else:
                ids = await read_eligible_owner_batch(
                    db,
                    period_end=end,
                    after=after,
                    limit=1,
                    only_global_id=personal_test_owner,
                )
        if not ids:
            break
        ids = ids[: _MAX_PER_TICK - processed]
        after = ids[-1]
        # Independent groups: an unavailable read does not destroy
        # another
        # verified group. One bounded aggregate per source, no N
        # fallback.
        try:
            async with get_session_factory()() as db:
                refs = await read_daily_report_metrics(
                    db,
                    global_ids=ids,
                    period_start=start,
                    period_end=end,
                )
        except (SQLAlchemyError, ValueError):
            logger.warning("Daily report referral source unavailable")
            refs = {}
        try:
            async with get_session_factory()() as db:
                totals = await read_verified_current_totals(
                    db, global_ids=ids
                )
        except (SQLAlchemyError, ValueError):
            logger.warning(
                "Daily report total generation source unavailable"
            )
            totals = {}
        try:
            async with get_session_factory()() as db:
                intervals = await read_verified_interval_generation(
                    db,
                    global_ids=ids,
                    period_start=start,
                    period_end=end,
                )
        except (SQLAlchemyError, ValueError):
            logger.warning("Daily report interval source unavailable")
            intervals = {}
        try:
            async with get_session_factory()() as db:
                boundaries = await read_reporting_boundary_evidence(
                    db,
                    global_ids=ids,
                    period_start=start,
                    period_end=end,
                )
        except (SQLAlchemyError, ValueError):
            logger.warning("Daily report exact boundary unavailable")
            boundaries = {}
        outcomes = await asyncio.gather(
            *(
                process_owner(
                    gid,
                    VerifiedDailySources(
                        generation_period=intervals.get(gid),
                        generation_total=totals.get(gid),
                        referrals=referral_sources(refs[gid])
                        if gid in refs
                        else None,
                    ),
                    boundaries.get(gid),
                )
                for gid in ids
            )
        )
        for outcome in outcomes:
            if outcome != "not_processed":
                processed += 1
                counts[outcome] += 1
        if personal_test_owner is not None:
            break
    return {"status": "complete", "processed": processed, **counts}


async def run_owner_test_preview_once(
    *, global_id: int, request_id: str
) -> str:
    (
        'One explicitly requested TEST message, never reset/reclaim a '
        'daily period.\n\n    A new confirmed message replaces the '
        'interactive pointer for the same\n    already-sent period. '
        'The prior claim and no-retry state remain intact.\n    '
    )
    if configured_test_preview_request() != (global_id, request_id):
        return "disabled"
    from app.bot.bot import get_bot

    start, end = latest_daily_period(datetime.now(UTC))
    app_url = _webapp_url("/")
    if (
        not app_url.startswith("https://")
        or not DAILY_REPORT_ANIMATION.is_file()
    ):
        return "unavailable"
    # Independently qualified metrics, without any write to generation.
    async with get_session_factory()() as db:
        intervals = await read_verified_interval_generation(
            db,
            global_ids=[global_id],
            period_start=start,
            period_end=end,
        )
        totals = await read_verified_current_totals(
            db, global_ids=[global_id]
        )
        refs = await read_daily_report_metrics(
            db,
            global_ids=[global_id],
            period_start=start,
            period_end=end,
        )
    async with get_session_factory().begin() as db:
        preference = await locked_preference(db, global_id)
        state = await locked_report(db, global_id)
        if (
            preference is None
            or not preference.enabled
            or preference.language is None
            or state is None
            or state.delivery_status != "sent"
            or state.claim_period_end != end
            or state.period_start != start
            or state.period_end != end
            or state.telegram_message_id is None
            or await read_active_owner_global_id(db, gid=global_id)
            is None
        ):
            return "ineligible"
        try:
            channel = await resolve_telegram_notification_channel(
                db, global_id=global_id
            )
        except NotificationChannelError:
            return "ineligible"
        if channel is None or channel.tg_id != state.telegram_chat_id:
            return "ineligible"
        observed_at = await report_statement_timestamp(db)
        if (
            observed_at is None
            or latest_daily_period(observed_at)[1] != end
        ):
            return "ineligible"
        report = prepare_daily_report(
            global_id=global_id,
            period_start=start,
            period_end=end,
            prepared_at=observed_at,
            current=VerifiedDailySources(
                generation_period=intervals.get(global_id),
                generation_total=totals.get(global_id),
                referrals=referral_sources(refs[global_id])
                if global_id in refs
                else None,
            ),
            prior=read_prior_verified_sources(state),
        )
        card = render_daily_report(
            report_facts(
                period_start=start,
                period_end=end,
                sources=report.sources,
            ),
            language=preference.language,
            enabled=True,
            revision=preference.revision,
            animation=FSInputFile(DAILY_REPORT_ANIMATION),
            app_url=app_url,
        )
        old_message_id, chat_id, revision = (
            state.telegram_message_id,
            channel.tg_id,
            preference.revision,
        )
        if not await claim_owner_preview_request(
            db, global_id=global_id, request_id=request_id
        ):
            return "already_claimed"
    # A durable external request marker is committed first. Never retry
    # an
    # uncertain Telegram send, even after a service restart.
    if configured_test_preview_request() != (global_id, request_id):
        return "disabled"
    async with get_session_factory()() as db:
        preference = await locked_preference(db, global_id)
        state = await locked_report(db, global_id)
        try:
            channel = await resolve_telegram_notification_channel(
                db, global_id=global_id
            )
        except NotificationChannelError:
            return "ineligible"
        if (
            preference is None
            or not preference.enabled
            or preference.revision != revision
            or state is None
            or state.delivery_status != "sent"
            or state.claim_period_end != end
            or state.telegram_message_id != old_message_id
            or state.telegram_chat_id != chat_id
            or channel is None
            or channel.tg_id != chat_id
        ):
            return "ineligible"
    try:
        async with asyncio.timeout(_SEND_TIMEOUT):
            result = await get_bot().send_animation(
                chat_id=chat_id,
                animation=card.animation,
                caption="TEST\n" + card.caption,
                reply_markup=card.reply_markup,
                parse_mode=None,
                protect_content=True,
            )
    except (TelegramBadRequest, TelegramForbiddenError):
        return "failed"
    except Exception:
        return "unknown"
    if result.chat.id != chat_id or result.message_id <= 0:
        return "unknown"
    async with get_session_factory().begin() as db:
        preference = await locked_preference(db, global_id)
        state = await locked_report(db, global_id)
        if (
            preference is None
            or not preference.enabled
            or preference.revision != revision
            or state is None
            or state.delivery_status != "sent"
            or state.claim_period_end != end
            or state.telegram_message_id != old_message_id
            or state.telegram_chat_id != chat_id
        ):
            return "sent_pointer_unchanged"
        # Update presentation evidence and the confirmed pointer only.
        # Never
        # reset or advance claim_period_end, claimed_at or
        # delivery_status.
        for name, value in report.state_values().items():
            setattr(state, name, value)
        state.telegram_message_id = result.message_id
    return "sent"
