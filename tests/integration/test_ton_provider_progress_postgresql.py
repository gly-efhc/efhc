"""Isolated PostgreSQL progress, CAS and provider guard qualification."""
from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text

from app.scheduler.ton_provider_schedule import ProviderProgress, ProviderScope
from app.services import scheduler_maintenance_service as maintenance

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def scopes():
    wallet = "0:" + uuid.uuid4().hex * 2
    return (
        ProviderScope("mainnet", "tonapi", wallet, "native"),
        ProviderScope("mainnet", "toncenter", wallet, "native"),
    )


async def test_provider_locks_are_independent_and_survive_work_commit(integration_session_factory):
    factory = integration_session_factory
    a, b = scopes()
    async with factory() as lock_a, factory() as lock_b, factory() as work:
        assert (await maintenance.try_ton_advisory_lock(lock_a, *a.advisory_keys)).scalar_one()
        assert (await maintenance.try_ton_advisory_lock(lock_b, *b.advisory_keys)).scalar_one()
        assert not (await maintenance.try_ton_advisory_lock(work, *a.advisory_keys)).scalar_one()
        await work.commit()
        assert not (await maintenance.try_ton_advisory_lock(work, *a.advisory_keys)).scalar_one()
        await work.rollback()
        await lock_a.rollback()
        assert (await maintenance.try_ton_advisory_lock(work, *a.advisory_keys)).scalar_one()
        await work.rollback()


async def test_restart_cas_and_rollback(integration_session_factory):
    factory = integration_session_factory
    scope, other = scopes()
    first = ProviderProgress(100, 200)
    async def apply(expected, progress):
        async with factory() as db, db.begin():
            return await maintenance.stage_provider_continuation(
                db, scope, expected=expected, progress=progress)
    try:
        assert await apply(None, first)
        async with factory() as db:
            loaded, raw = await maintenance.read_provider_progress(db, scope)
            assert loaded == first
            assert await maintenance.read_provider_progress(db, other) == (None, None)
        # Two independent workers use exactly the same persisted revision.
        second = first.resume(scope, before_lt=42)
        alternate = first.resume(scope, before_lt=41)
        results = await asyncio.gather(apply(raw, second), apply(raw, alternate))
        assert sorted(results) == [False, True]
        winner = second if results[0] else alternate
        async with factory() as db:
            current, current_raw = await maintenance.read_provider_progress(db, scope)
            assert current == winner
            assert await maintenance.stage_provider_continuation(
                db, scope, expected=current_raw, progress=winner.resume(scope, before_lt=40))
            await db.rollback()
        async with factory() as db:
            assert (await maintenance.read_provider_progress(db, scope))[0] == winner
            assert await maintenance.read_provider_progress(db, other) == (None, None)
    finally:
        async with factory() as db, db.begin():
            await db.execute(text("DELETE FROM efhc_core.app_settings WHERE key = :key"),
                             {"key": scope.key})


async def test_initial_uncovered_window_survives_restart_without_advancing(integration_session_factory):
    factory = integration_session_factory
    scope, other = scopes()
    try:
        async with factory() as db, db.begin():
            progress = await maintenance.load_or_initialize_provider_progress(
                db, scope, window_start=100, window_end=200)
            assert progress == ProviderProgress(100, 200)
        async with factory() as db, db.begin():
            same = await maintenance.load_or_initialize_provider_progress(
                db, scope, window_start=300, window_end=400)
            assert same == progress
            assert await maintenance.read_provider_progress(db, other) == (None, None)
        async with factory() as db:
            await maintenance.load_or_initialize_provider_progress(
                db, other, window_start=100, window_end=200)
            await db.rollback()
        async with factory() as db:
            assert (await maintenance.read_provider_progress(db, scope))[0] == progress
            assert await maintenance.read_provider_progress(db, other) == (None, None)
    finally:
        async with factory() as db, db.begin():
            await db.execute(text("DELETE FROM efhc_core.app_settings WHERE key = :key"),
                             {"key": scope.key})
