"""Isolated PostgreSQL proof of retention serialization, without financial writes."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from app.crud import financial_retention_crud as crud
from app.scheduler import financial_retention as scheduler
from app.services import financial_retention_service as service

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def install_session_factory(monkeypatch, factory):
    @asynccontextmanager
    async def session_scope():
        async with factory() as db:
            yield db

    monkeypatch.setattr(service, "db_session", session_scope)


@pytest.mark.parametrize("outcome", ["success", "exception", "cancel"])
async def test_retention_lock_survives_work_commit_and_releases_on_exit(
    integration_session_factory, monkeypatch, outcome,
):
    factory = integration_session_factory
    install_session_factory(monkeypatch, factory)
    entered = asyncio.Event()
    proceed = asyncio.Event()
    stats = service.RetentionRunStats(False, 0, {}, 0, 0)

    async def synthetic_retention(db, *, now):
        # This is a separate, non-financial work session, no DML/DDL.
        await db.execute(text("SELECT 1"))
        await db.commit()
        entered.set()
        await proceed.wait()
        if outcome == "exception":
            raise RuntimeError("synthetic retention failure")
        return stats

    work = AsyncMock(side_effect=synthetic_retention)
    monkeypatch.setattr(service, "run_simple_financial_retention", work)
    task = asyncio.create_task(scheduler.run_once())
    try:
        await asyncio.wait_for(entered.wait(), timeout=10)
        # The work commit must not release the independent advisory lock.
        assert await scheduler.run_once() == {
            "skipped": True, "reason": "retention_lock_busy",
        }
        assert work.await_count == 1
        if outcome == "cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            proceed.set()
            if outcome == "exception":
                with pytest.raises(RuntimeError, match="synthetic retention failure"):
                    await task
            else:
                assert (await task)["cleanup_triggered"] is False
        async with factory() as probe, probe.begin():
            assert await crud.try_retention_advisory_lock(
                probe, service._RETENTION_ADVISORY_LOCK,
            )
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_historical_session_lock_blocks_new_transaction_lock(
    async_engine, integration_session_factory, monkeypatch,
):
    install_session_factory(monkeypatch, integration_session_factory)
    work = AsyncMock()
    monkeypatch.setattr(service, "run_simple_financial_retention", work)
    params = {"key": service._RETENTION_ADVISORY_LOCK}
    async with async_engine.connect() as old:
        acquired = await old.execute(text("SELECT pg_try_advisory_lock(:key)"), params)
        assert acquired.scalar_one() is True
        try:
            assert await scheduler.run_once() == {
                "skipped": True, "reason": "retention_lock_busy",
            }
            work.assert_not_awaited()
        finally:
            released = await old.execute(text("SELECT pg_advisory_unlock(:key)"), params)
            assert released.scalar_one() is True
