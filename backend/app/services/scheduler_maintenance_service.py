(
    'Application use cases for scheduled maintenance; caller owns '
    'transactions.'
)

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.crud import scheduler_maintenance_crud as crud
from app.domain.ton_provider_schedule import (
    ProviderProgress,
    ProviderScope,
)
from app.models.ads_models import AdProviderDailyMetric
from sqlalchemy.ext.asyncio import AsyncSession


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    return start, start + timedelta(days=1)


async def aggregate_ads_day(db: Any, day: date) -> int:
    start, end = _day_bounds(day)
    await crud.clear_ads_daily_metrics(db, day)

    # Попытки mediation считаем по append-only событиям provider. Это
    # важно
    # для цепочки A → no-fill → B: запрос/no-fill A не должен исчезать
    # из
    # суточной статистики только потому, что финальный показ выполнил B.
    event_rows = (
        await crud.read_ads_daily_events(db, start, end)
    ).all()

    # Revenue относится к фактически показавшей сети и хранится на
    # session;
    # event telemetry не суммируем, чтобы не задвоить одну цену на
    # нескольких
    # lifecycle-событиях.
    revenue_rows = (
        await crud.read_ads_daily_revenue(db, start, end)
    ).all()

    def _key(
        provider: Any, country: Any, language: Any, task: Any
    ) -> tuple[str, str | None, str | None, str | None]:
        return (
            str(provider or ""),
            str(country) if country else None,
            str(language) if language else None,
            str(task) if task else None,
        )

    event_by_key = {
        _key(
            row.provider,
            row.country_code,
            row.app_language,
            row.task_code,
        ): row
        for row in event_rows
        if row.provider
    }
    revenue_by_key = {
        _key(
            row.provider,
            row.country_code,
            row.app_language,
            row.task_code,
        ): row
        for row in revenue_rows
        if row.provider
    }
    all_keys = sorted(
        set(event_by_key) | set(revenue_by_key),
        key=lambda item: tuple(x or "" for x in item),
    )

    written = 0
    for key in all_keys:
        provider, country_code, app_language, task_code = key
        events = event_by_key.get(key)
        revenue = revenue_by_key.get(key)
        crud.stage_ads_daily_metric(
            db,
            AdProviderDailyMetric(
                metric_date=day,
                provider=provider,
                country_code=country_code,
                app_language=app_language,
                task_code=task_code,
                requests=int(getattr(events, "requests", 0) or 0),
                fills=int(getattr(events, "fills", 0) or 0),
                impressions=int(getattr(events, "impressions", 0) or 0),
                completed_views=int(
                    getattr(events, "completed_views", 0) or 0
                ),
                valued_events=int(
                    getattr(events, "valued_events", 0) or 0
                ),
                clicks=int(getattr(events, "clicks", 0) or 0),
                fallbacks_in=int(
                    getattr(events, "fallbacks_in", 0) or 0
                ),
                fallbacks_out=int(
                    getattr(events, "fallbacks_out", 0) or 0
                ),
                errors=int(getattr(events, "errors", 0) or 0),
                no_fill=int(getattr(events, "no_fill", 0) or 0),
                estimated_revenue_usd=Decimal(
                    getattr(revenue, "estimated", 0) or 0
                ),
                confirmed_revenue_usd=Decimal(
                    getattr(revenue, "confirmed", 0) or 0
                ),
            ),
        )
        written += 1
    return written


async def rotate_ads(db: AsyncSession) -> tuple[int, int]:
    # Истёкшие объявления -> inactive
    q1 = await crud.expire_ads(db)
    expired = int(getattr(q1, "rowcount", 0) or 0)

    # Те, что попали в окно -> active (если были draft)
    q2 = await crud.activate_ads(db)
    activated = int(getattr(q2, "rowcount", 0) or 0)

    return expired, activated


async def delete_credited_task_locks(
    db: AsyncSession, cutoff: datetime
) -> int:
    result = await crud.delete_credited_task_locks(db, cutoff)
    return int(getattr(result, "rowcount", 0) or 0)


async def insert_daily_report_log(
    db: AsyncSession, params: dict[str, Any]
):
    return await crud.insert_daily_report_log(db, params)


async def read_pending_withdrawals(db: AsyncSession):
    result = await crud.read_pending_withdrawals(db)
    return result.scalars().all()


async def try_ton_advisory_lock(db: AsyncSession, k1: int, k2: int):
    return await crud.try_ton_advisory_lock(db, k1, k2)


async def increment_reconcile_counter(db: AsyncSession, key: str):
    return await crud.increment_reconcile_counter(db, key)


async def record_reconcile_success(db: AsyncSession):
    return await crud.record_reconcile_success(db)


async def insert_ton_scheduler_log(
    db: AsyncSession, params: dict[str, Any]
):
    return await crud.insert_ton_scheduler_log(db, params)


async def read_ton_activity_last_success(db: AsyncSession):
    return await crud.read_ton_activity_last_success(db)


async def record_ton_activity_success(
    db: AsyncSession, params: dict[str, Any]
):
    return await crud.record_ton_activity_success(db, params)


async def read_provider_progress(
    db: AsyncSession,
    scope: ProviderScope,
) -> tuple[ProviderProgress | None, str | None]:
    result = await crud.read_ton_provider_progress(db, scope.key)
    raw = result.scalar_one_or_none()
    return (
        (ProviderProgress.decode(scope, raw), raw)
        if raw is not None
        else (None, None)
    )


async def stage_provider_continuation(
    db: AsyncSession,
    scope: ProviderScope,
    *,
    expected: str | None,
    progress: ProviderProgress,
) -> bool:
    (
        'CAS only scan continuation, not coverage or a completed '
        'slot.\n\n    The caller must stage this after durable '
        'accounting of all returned rows.\n    This function '
        'deliberately cannot establish coverage or finality.\n    '
    )
    progress.validate(scope)
    if expected is None:
        if (
            progress.revision != 0
            or progress.covered_until is not None
            or progress.last_completed_slot is not None
            or progress.before_lt is not None
        ):
            raise ValueError("invalid initial progress")
    else:
        old = ProviderProgress.decode(scope, expected)
        wanted = (
            old.replay_uncovered(scope)
            if progress.before_lt is None
            else old.resume(scope, before_lt=progress.before_lt)
        )
        if progress != wanted:
            raise ValueError("invalid continuation transition")
    return await crud.compare_set_ton_provider_progress(
        db, scope.key, expected, progress.encode(scope)
    )


async def stage_isolated_provider_completion(
    db: AsyncSession,
    scope: ProviderScope,
    *,
    expected: str,
    progress: ProviderProgress,
    slot: int,
) -> bool:
    (
        'CI-only completion CAS. The Watcher owns evidence and the '
        'transaction.'
    )
    from app.core.config_core import get_settings

    if get_settings().ENV != "ci":
        raise RuntimeError(
            "isolated coverage qualification requires CI"
        )
    old = ProviderProgress.decode(scope, expected)
    if progress != old.complete_isolated_window(scope, slot=slot):
        raise ValueError("invalid qualification completion transition")
    return await crud.compare_set_ton_provider_progress(
        db, scope.key, expected, progress.encode(scope)
    )


async def stage_provider_window_completion(
    db: AsyncSession,
    scope: ProviderScope,
    *,
    expected: str,
    progress: ProviderProgress,
    slot: int,
    queued_slice: bool = False,
    target_end: int = 0,
) -> bool:
    (
        'Persist a runtime completion transition after Watcher proves '
        'coverage.'
    )
    from app.domain.ton_provider_schedule import (
        PERIOD_SEC,
        PHASE_RESERVE_SEC,
    )

    old = ProviderProgress.decode(scope, expected)
    next_end = (
        old.queued_next_window_end(target_end) if queued_slice else max(
            old.window_end + PERIOD_SEC, slot - PHASE_RESERVE_SEC
        )
    )
    if progress != old.complete_window(
        scope, slot=slot, next_window_end=next_end,
        queued_slice=queued_slice,
    ):
        raise ValueError("invalid provider window completion")
    return await crud.compare_set_ton_provider_progress(
        db, scope.key, expected, progress.encode(scope)
    )


async def claim_provider_dispatch(
    db: AsyncSession, scope: ProviderScope, slot: int
) -> bool:
    (
        'Claim a scheduled slot across restarts and serverless '
        'invocations.'
    )
    from app.domain.ton_provider_schedule import latest_due_slot

    if latest_due_slot(scope.provider, slot) != slot:
        raise ValueError("invalid provider dispatch slot")
    key = f"{scope.key}.dispatch"
    result = await crud.read_ton_provider_progress(db, key)
    last = result.scalar_one_or_none()
    if last is not None and int(last) >= slot:
        return False
    return await crud.compare_set_ton_provider_progress(
        db, key, last, str(slot)
    )


async def stage_narrow_provider_window(
    db: AsyncSession,
    scope: ProviderScope,
    *,
    expected: str,
    progress: ProviderProgress,
) -> bool:
    (
        'CAS a narrower uncovered window without changing the coverage '
        'boundary.'
    )
    old = ProviderProgress.decode(scope, expected)
    if progress != old.narrow_uncovered_window(scope):
        raise ValueError("invalid narrowed provider window")
    return await crud.compare_set_ton_provider_progress(
        db, scope.key, expected, progress.encode(scope)
    )


async def record_provider_candidate_diagnostic(
    db: AsyncSession,
    scope: ProviderScope,
    *,
    status: str,
    duration: int,
    payload: str,
) -> None:
    if status not in ("observed", "partial"):
        raise ValueError("invalid candidate diagnostic status")
    await crud.insert_ton_candidate_diagnostic(
        db,
        {
            "task_name": f"ton_sdk_candidate_{scope.provider}",
            "status": status,
            "duration": max(0, duration),
            "payload": payload,
            "error_text": None,
        },
    )


async def record_provider_pass_warning(
    *,
    provider: str,
    slot: int,
    elapsed: float,
    outcome: str,
) -> None:
    (
        'Separate diagnostic transaction; no financial status or '
        'coverage change.'
    )
    import json
    import math

    from app.core.database_core import db_session
    from app.domain.ton_provider_schedule import (
        PASS_WARNING_SEC,
        PHASE_SEC,
        latest_due_slot,
    )

    if (
        provider not in PHASE_SEC
        or latest_due_slot(provider, slot) != slot
    ):
        raise ValueError("invalid warning provider or slot")
    if not math.isfinite(elapsed) or elapsed <= PASS_WARNING_SEC:
        return
    async with db_session() as db:
        try:
            await crud.insert_ton_candidate_diagnostic(
                db,
                {
                    "task_name": f"ton_sdk_candidate_{provider}",
                    "status": "warning",
                    "duration": int(elapsed),
                    "error_text": "TON_PROVIDER_PASS_OVER_840_SEC",
                    "payload": json.dumps(
                        {
                            "kind": "provider_pass_warning",
                            "provider": provider,
                            "slot": slot,
                            "duration_seconds": elapsed,
                            "threshold_seconds": PASS_WARNING_SEC,
                            "outcome": outcome,
                            "coverage_proven": False,
                        },
                        allow_nan=False,
                    ),
                },
            )
            await db.commit()
        except BaseException:
            await db.rollback()
            raise


async def load_or_initialize_provider_progress(
    db: AsyncSession,
    scope: ProviderScope,
    *,
    window_start: int,
    window_end: int,
) -> ProviderProgress:
    (
        'Persist an initial *uncovered* window before network work.\n\n'
        '    The caller holds the provider guard and owns '
        'commit/rollback. A persisted\n    window is resumed as-is; '
        'the requested window cannot replace it. CAS\n    conflict is '
        'retried by the scheduler, never resolved by overwriting.\n    '
    )
    current, _ = await read_provider_progress(db, scope)
    if current is not None:
        return current
    initial = ProviderProgress(window_start, window_end)
    if not await stage_provider_continuation(
        db, scope, expected=None, progress=initial
    ):
        raise RuntimeError("provider progress initialization conflict")
    return initial
