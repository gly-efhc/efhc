"""Оркестратор расписания TON Inbox и совместимые точки входа."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging_core import get_logger
from app.services.ton_inbox_service import (
    ACTIVITY_COOLDOWN_SEC,
    ACTIVITY_REPLAY_SECONDS,
    INTERVAL_SEC,
    LOCK_KEY1,
    LOCK_KEY2,
    RECONCILE_EVERY_TICKS,
    RECONCILE_HOURS,
    SCHEMA,
    TASK_TIMEOUT_SEC,
    TON_POLL_LIMIT,
    TON_RETRY_LIMIT,
    TickResult,
    run_once,
    run_scheduled_maintenance,
    run_tick,
)

logger = get_logger(__name__)

__all__ = [
    "ACTIVITY_COOLDOWN_SEC",
    "ACTIVITY_REPLAY_SECONDS",
    "INTERVAL_SEC",
    "LOCK_KEY1",
    "LOCK_KEY2",
    "RECONCILE_EVERY_TICKS",
    "RECONCILE_HOURS",
    "SCHEMA",
    "TASK_TIMEOUT_SEC",
    "TON_POLL_LIMIT",
    "TON_RETRY_LIMIT",
    "TickResult",
    "run_forever",
    "run_once",
    "run_tick",
]


async def run_forever(
    session_factory: (
        Callable[[], AbstractAsyncContextManager[AsyncSession]] | None
    ) = None,
) -> None:
    """Compatibility loop using the canonical persistent run_once."""
    if session_factory is not None:
        logger.warning(
            "custom session_factory is ignored; use run_once tests"
        )
    while True:
        try:
            result = await run_scheduled_maintenance()
            logger.info(
                "check_ton_inbox: result=%s",
                result,
            )
            await asyncio.sleep(INTERVAL_SEC)
        except asyncio.CancelledError:
            logger.info(
                "check_ton_inbox: cancellation передан lifecycle owner"
            )
            raise
