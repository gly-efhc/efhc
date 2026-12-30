"""One TEST maintenance lifecycle: optional energy, collection and authorized daily report.

The collection job only reads the public blockchain and stores raw evidence.
It cannot start transaction watchers or alter financial VIP state.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

log = logging.getLogger("efhc.demo_backend.scheduler")


async def refresh_hourly_ranks() -> None:
    """Use the canonical persistent hourly claim, including startup catch-up."""
    from app.core.database_core import db_session
    from app.services.ranks_service import run_hourly_rank_update_if_due

    async with db_session() as db:
        meta, updated, due_hour = await run_hourly_rank_update_if_due(db)
        if updated:
            log.info("DEMO_RANKS_UPDATED users=%s due_hour=%s",
                     meta.total_users, due_hour.isoformat())


async def periodic_energy(stop: asyncio.Event, period: int) -> None:
    await periodic_maintenance(
        stop, energy_enabled=True, energy_period=period, collection_period=None,
    )


async def periodic_maintenance(
    stop: asyncio.Event, *, energy_enabled: bool,
    energy_period: int, collection_period: int | None,
    personal_report_owner: int | None = None,
    mass_report_start: datetime | None = None,
    preview_request: tuple[int, str] | None = None,
    ads_reporting_enabled: bool = False,
) -> None:
    loop = asyncio.get_running_loop()
    never = float("inf")
    energy_due = loop.time() + energy_period if energy_enabled else never
    collection_due = loop.time() if collection_period is not None else never
    ranks_due = loop.time() if collection_period is not None else never
    if personal_report_owner is not None and mass_report_start is not None:
        raise ValueError("Conflicting daily report modes")
    report_due = (
        loop.time() + max(0.0, (mass_report_start - datetime.now(UTC)).total_seconds())
        if mass_report_start is not None else loop.time() if personal_report_owner is not None else never
    )
    preview_due = loop.time() if preview_request is not None else never
    ads_report_due = loop.time() if ads_reporting_enabled else never
    economy_due = loop.time()
    storage_due = loop.time()
    while not stop.is_set():
        now = loop.time()
        if ranks_due <= now:
            try:
                await refresh_hourly_ranks()
            except Exception:
                log.exception("DEMO_RANKS_UPDATE_FAILED")
            ranks_due = loop.time() + 600
        if stop.is_set():
            break
        if economy_due <= loop.time():
            try:
                from app.services.admin.admin_economy_monthly_service import run_once
                result = await run_once()
                log.info("DEMO_ECONOMY_MONTHLY %s", result["state"])
                due = datetime.fromisoformat(result["next_due_at"])
                delay = max(0.0, (due - datetime.now(UTC)).total_seconds())
                # In a catch-up, only one closed month per existing tick.
                economy_due = loop.time() + max(delay, 600.0)
            except Exception:
                log.exception("DEMO_ECONOMY_MONTHLY_FAILED")
                economy_due = loop.time() + 600
        if stop.is_set():
            break
        if storage_due <= loop.time():
            try:
                from app.services.admin.admin_storage_status_service import run_once
                await run_once()
            except Exception:
                log.exception("DEMO_STORAGE_OBSERVATION_FAILED")
            # Existing service independently coalesces each UTC hour.
            storage_due = loop.time() + 600
        if stop.is_set():
            break
        if collection_due <= loop.time():
            try:
                from app.services.vip_collection_monitor import run_once
                result = await run_once()
                log.info("DEMO_VIP_COLLECTION_OBSERVATION %s", result)
            except Exception as exc:
                log.warning("DEMO_VIP_COLLECTION_OBSERVATION_FAILED %s", type(exc).__name__)
            collection_due = loop.time() + collection_period
        if stop.is_set():
            break
        if energy_due <= loop.time():
            try:
                from app.scheduler.generate_energy import run_once
                await run_once()
            except Exception:
                log.exception("DEMO_NEON_ENERGY_TICK_FAILED")
            energy_due = loop.time() + energy_period
        if stop.is_set():
            break
        if preview_request is not None and preview_due <= loop.time():
            try:
                from app.services.daily_report_delivery import run_owner_test_preview_once
                outcome = await run_owner_test_preview_once(
                    global_id=preview_request[0], request_id=preview_request[1],
                )
                log.info("DEMO_OWNER_DAILY_PREVIEW %s", outcome)
            except Exception as exc:
                log.warning("DEMO_OWNER_DAILY_PREVIEW_FAILED %s", type(exc).__name__)
            # One attempt in this lifecycle. The durable external request marker
            # also makes an uncertain send terminal across restarts.
            preview_due = never
        if mass_report_start is not None and report_due <= loop.time():
            try:
                from app.services.daily_report_delivery import latest_daily_period, run_daily_reports_once
                result = await run_daily_reports_once()
                log.info("DEMO_DAILY_REPORT %s", result)
                # Coalesce completed periods; use the existing bounded tick for
                # remaining recipients. An empty qualified pass sleeps to the next boundary.
                wall_now = datetime.now(UTC)
                next_boundary = latest_daily_period(wall_now)[1] + timedelta(days=1)
                delay = max(0.0, (next_boundary - wall_now).total_seconds())
                if result.get("status") != "complete" or result.get("processed", 0):
                    delay = min(delay, 600.0)
                report_due = loop.time() + delay
            except Exception as exc:
                log.warning("DEMO_DAILY_REPORT_FAILED %s", type(exc).__name__)
                report_due = loop.time() + 600
        if personal_report_owner is not None and report_due <= loop.time():
            try:
                from app.services.daily_report_delivery import run_daily_reports_once
                result = await run_daily_reports_once(personal_test_owner=personal_report_owner)
                log.info("DEMO_PERSONAL_DAILY_REPORT %s", result)
                # A confirmed send, failure or unknown outcome is terminal.
                # Other outcomes may be transient; the exact-period durable
                # claim itself prevents any repeated Telegram send.
                terminal = result.get("status") == "disabled" or any(
                    result.get(key, 0) for key in ("sent", "failed", "unknown")
                )
                report_due = never if terminal else loop.time() + 600
            except Exception as exc:
                log.warning("DEMO_PERSONAL_DAILY_REPORT_FAILED %s", type(exc).__name__)
                report_due = loop.time() + 600
        if ads_reporting_enabled and ads_report_due <= loop.time():
            try:
                from app.services.ads.provider_reporting_service import import_provider_reports
                result = await import_provider_reports(datetime.now(UTC).date())
                log.info("DEMO_ADS_PROVIDER_REPORT %s", result)
            except Exception as exc:
                log.warning("DEMO_ADS_PROVIDER_REPORT_FAILED %s", type(exc).__name__)
            wall_now = datetime.now(UTC)
            midnight = (wall_now + timedelta(days=1)).replace(hour=2, minute=0, second=0, microsecond=0)
            ads_report_due = loop.time() + max(0.0, (midnight - wall_now).total_seconds())
        delay = min(energy_due, collection_due, ranks_due, report_due, preview_due, ads_report_due, economy_due, storage_due) - loop.time()
        if delay == never:
            await stop.wait()
        else:
            try:
                await asyncio.wait_for(stop.wait(), timeout=max(0.0, delay))
            except TimeoutError:
                pass
