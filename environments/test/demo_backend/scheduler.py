"""One TEST maintenance lifecycle: optional energy and collection observation.

The collection job only reads the public blockchain and stores raw evidence.
It cannot start transaction watchers or alter financial VIP state.
"""
from __future__ import annotations

import asyncio
import logging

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
) -> None:
    loop = asyncio.get_running_loop()
    never = float("inf")
    energy_due = loop.time() + energy_period if energy_enabled else never
    collection_due = loop.time() if collection_period is not None else never
    ranks_due = loop.time() if collection_period is not None else never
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
        delay = min(energy_due, collection_due, ranks_due) - loop.time()
        if delay == never:
            await stop.wait()
        else:
            try:
                await asyncio.wait_for(stop.wait(), timeout=max(0.0, delay))
            except TimeoutError:
                pass
