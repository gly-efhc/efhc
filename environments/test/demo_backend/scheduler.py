"""One TEST maintenance lifecycle: optional energy, collection and authorized daily report.

The collection job only reads the public blockchain and stores raw evidence.
It cannot start transaction watchers or alter financial VIP state.
Separately authorized Shop recovery checks only its own open TEST intents.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

log = logging.getLogger("efhc.demo_backend.scheduler")


def _job_error() -> dict[str, str]:
    return {"status": "error", "detail": "DEMO_JOB_EXCEPTION"}


def _delivery_evidence(result):
    if isinstance(result, dict) and any(result.get(key, 0) for key in ("failed", "unknown")):
        return {"status": "error", "detail": "DELIVERY_INCOMPLETE"}
    return result


def _ads_evidence(result):
    if isinstance(result, dict):
        values = tuple(result.values())
        if "unavailable" in values:
            return {"status": "error", "detail": "PROVIDER_UNAVAILABLE"}
        if values and all(v in ("not_configured", "already_attempted") for v in values):
            return {"status": "skipped"}
    return result


async def refresh_hourly_ranks() -> None:
    """Use the canonical persistent hourly claim, including startup catch-up."""
    from app.core.database_core import db_session
    from app.services.ranks_service import run_hourly_rank_update_if_due

    async with db_session() as db:
        meta, updated, due_hour = await run_hourly_rank_update_if_due(db)
        if updated:
            log.info("DEMO_RANKS_UPDATED users=%s due_hour=%s",
                     meta.total_users, due_hour.isoformat())


async def recover_test_shop_payments() -> dict[str, object]:
    """Only exact TEST Shop intents, never the broad inbox worker."""
    from app.core.database_core import db_session
    from app.crud.scheduler_maintenance_crud import try_ton_advisory_lock
    from app.services.shop_submission_service import recover_pending_shop_tail
    from app.services.ton_inbox_service import LOCK_KEY1, LOCK_KEY2
    from app.services.ton_verification_dispatcher import dispatch_scheduler_tick

    # Same cross-replica exclusion as the explicit signed Shop check.
    async with db_session() as guard_db:
        guard = await try_ton_advisory_lock(guard_db, LOCK_KEY1, LOCK_KEY2)
        if not guard.scalar_one():
            return {"status": "skipped"}
        tick_no = int(datetime.now(UTC).timestamp()) // 600
        stats = await recover_pending_shop_tail(
            tick_no, reserve_scheduled_phase=False, queued_runtime=True,
        )
    # No broad history, payout or provider phase can be seeded by TEST.
    await dispatch_scheduler_tick(
        kinds=('shop_submission', 'deposit_submission'), seed=False,
    )
    if stats.get("error_retry") or stats.get("error_network_retry"):
        return {"status": "error", "error_code": "SHOP_RECOVERY_INCOMPLETE"}
    if not stats.get('targets') or stats.get("provider_busy"):
        return {"status": "skipped"}
    return {"status": "ok"}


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
    shop_recovery_enabled: bool = False,
    publish_background: bool = False,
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
    daily_economy_due = loop.time()
    storage_due = loop.time()
    shop_due = loop.time() if shop_recovery_enabled else never
    names = ["economy_monthly", "economy_daily", "storage_database_size"]
    if collection_period is not None:
        names.extend(["update_ranks", "vip_collection_observation"])
    if energy_enabled:
        names.append("generate_energy")
    if preview_request is not None:
        names.append("daily_report_preview")
    if personal_report_owner is not None or mass_report_start is not None:
        names.append("bot_daily_report")
    if ads_reporting_enabled:
        names.append("ads_provider_report")
    if shop_recovery_enabled:
        names.append("shop_payments_sync")
    interval = min(600, energy_period if energy_enabled else 600,
                   collection_period or 600)
    while not stop.is_set():
        now = loop.time()
        results: dict[str, object] = {}
        run = None
        if publish_background:
            from app.services.scheduler_background_health import begin_background_run
            run = await begin_background_run(
                "test", started_at=datetime.now(UTC),
                interval_sec=interval, max_age_sec=max(600, interval),
            )
        if ranks_due <= now:
            try:
                results["update_ranks"] = await refresh_hourly_ranks()
            except Exception:
                results["update_ranks"] = _job_error()
                log.exception("DEMO_RANKS_UPDATE_FAILED")
            ranks_due = loop.time() + 600
        if stop.is_set():
            break
        if shop_due <= loop.time():
            try:
                results["shop_payments_sync"] = await recover_test_shop_payments()
            except Exception:
                results["shop_payments_sync"] = _job_error()
                log.exception("DEMO_SHOP_RECOVERY_FAILED")
            shop_due = loop.time() + 600
        if stop.is_set():
            break
        if economy_due <= loop.time():
            try:
                from app.services.admin.admin_economy_monthly_service import run_once
                result = await run_once()
                results["economy_monthly"] = result
                log.info("DEMO_ECONOMY_MONTHLY %s", result["state"])
                due = datetime.fromisoformat(result["next_due_at"])
                delay = max(0.0, (due - datetime.now(UTC)).total_seconds())
                # In a catch-up, only one closed month per existing tick.
                economy_due = loop.time() + max(delay, 600.0)
            except Exception:
                results["economy_monthly"] = _job_error()
                log.exception("DEMO_ECONOMY_MONTHLY_FAILED")
                economy_due = loop.time() + 600
        if stop.is_set():
            break
        if daily_economy_due <= loop.time():
            try:
                from app.services.admin.admin_economy_daily_service import run_once
                result = await run_once()
                results["economy_daily"] = result
                log.info("DEMO_ECONOMY_DAILY %s", result["state"])
                raw_due = result.get("next_due_at")
                delay = (
                    max(0.0, (datetime.fromisoformat(raw_due) - datetime.now(UTC)).total_seconds())
                    if raw_due else 600.0
                )
                # Same bounded cadence as the canonical daily worker.
                daily_economy_due = loop.time() + max(delay, 600.0)
            except Exception:
                results["economy_daily"] = _job_error()
                log.exception("DEMO_ECONOMY_DAILY_FAILED")
                daily_economy_due = loop.time() + 600
        if stop.is_set():
            break
        if storage_due <= loop.time():
            try:
                from app.services.admin.admin_storage_status_service import run_once
                results["storage_database_size"] = await run_once()
            except Exception:
                results["storage_database_size"] = _job_error()
                log.exception("DEMO_STORAGE_OBSERVATION_FAILED")
            # Existing service independently coalesces each UTC hour.
            storage_due = loop.time() + 600
        if stop.is_set():
            break
        if collection_due <= loop.time():
            try:
                from app.services.vip_collection_monitor import run_once
                result = await run_once()
                results["vip_collection_observation"] = result
                log.info("DEMO_VIP_COLLECTION_OBSERVATION %s", result)
            except Exception as exc:
                results["vip_collection_observation"] = _job_error()
                log.warning("DEMO_VIP_COLLECTION_OBSERVATION_FAILED %s", type(exc).__name__)
            collection_due = loop.time() + collection_period
        if stop.is_set():
            break
        if energy_due <= loop.time():
            try:
                from app.scheduler.generate_energy import run_once
                results["generate_energy"] = await run_once()
            except Exception:
                results["generate_energy"] = _job_error()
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
                results["daily_report_preview"] = _delivery_evidence(outcome)
                log.info("DEMO_OWNER_DAILY_PREVIEW %s", outcome)
            except Exception as exc:
                results["daily_report_preview"] = _job_error()
                log.warning("DEMO_OWNER_DAILY_PREVIEW_FAILED %s", type(exc).__name__)
            # One attempt in this lifecycle. The durable external request marker
            # also makes an uncertain send terminal across restarts.
            preview_due = never
        if mass_report_start is not None and report_due <= loop.time():
            try:
                from app.services.daily_report_delivery import latest_daily_period, run_daily_reports_once
                result = await run_daily_reports_once()
                results["bot_daily_report"] = _delivery_evidence(result)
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
                results["bot_daily_report"] = _job_error()
                log.warning("DEMO_DAILY_REPORT_FAILED %s", type(exc).__name__)
                report_due = loop.time() + 600
        if personal_report_owner is not None and report_due <= loop.time():
            try:
                from app.services.daily_report_delivery import run_daily_reports_once
                result = await run_daily_reports_once(personal_test_owner=personal_report_owner)
                results["bot_daily_report"] = _delivery_evidence(result)
                log.info("DEMO_PERSONAL_DAILY_REPORT %s", result)
                # A confirmed send, failure or unknown outcome is terminal.
                # Other outcomes may be transient; the exact-period durable
                # claim itself prevents any repeated Telegram send.
                terminal = result.get("status") == "disabled" or any(
                    result.get(key, 0) for key in ("sent", "failed", "unknown")
                )
                report_due = never if terminal else loop.time() + 600
            except Exception as exc:
                results["bot_daily_report"] = _job_error()
                log.warning("DEMO_PERSONAL_DAILY_REPORT_FAILED %s", type(exc).__name__)
                report_due = loop.time() + 600
        if ads_reporting_enabled and ads_report_due <= loop.time():
            try:
                from app.services.ads.provider_reporting_service import import_provider_reports
                result = await import_provider_reports(datetime.now(UTC).date())
                results["ads_provider_report"] = _ads_evidence(result)
                log.info("DEMO_ADS_PROVIDER_REPORT %s", result)
            except Exception as exc:
                results["ads_provider_report"] = _job_error()
                log.warning("DEMO_ADS_PROVIDER_REPORT_FAILED %s", type(exc).__name__)
            wall_now = datetime.now(UTC)
            midnight = (wall_now + timedelta(days=1)).replace(hour=2, minute=0, second=0, microsecond=0)
            ads_report_due = loop.time() + max(0.0, (midnight - wall_now).total_seconds())
        deadline = min(
            energy_due, collection_due, ranks_due, report_due,
            preview_due, ads_report_due, economy_due, daily_economy_due, storage_due, shop_due,
        )
        if run is not None:
            from app.core.scheduler_background_health import make_background_pass
            from app.services.scheduler_background_health import finish_background_run
            finished = datetime.now(UTC)
            next_due = (
                finished + timedelta(seconds=max(0.0, deadline - loop.time()))
                if deadline != never else None
            )
            await finish_background_run(
                run, finished_at=finished, next_due_at=next_due,
                summary=make_background_pass(
                    source="test", interval_sec=interval,
                    max_age_sec=max(600, interval), names=names, results=results,
                ),
            )
        delay = deadline - loop.time()
        if delay == never:
            await stop.wait()
        else:
            try:
                await asyncio.wait_for(stop.wait(), timeout=max(0.0, delay))
            except TimeoutError:
                pass
