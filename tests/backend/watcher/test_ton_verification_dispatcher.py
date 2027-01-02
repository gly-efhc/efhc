"""Central queue routing and durable positive slices, no real TON."""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.domain.ton_provider_schedule import (
    ProviderProgress, ProviderScope, VerificationSliceBudget,
)
from app.services import ton_verification_dispatcher as dispatcher


@pytest.mark.asyncio
async def test_center_first_shared_dispatch_respects_scoped_kinds(monkeypatch):
    db = SimpleNamespace(commit=AsyncMock())

    @asynccontextmanager
    async def session():
        yield db

    center = SimpleNamespace(kind="shop_submission", reference="9")
    api = SimpleNamespace(kind="deposit_submission", reference="1:60")
    claim = AsyncMock(side_effect=[center, api])
    run = AsyncMock(return_value="checked")
    monkeypatch.setattr(dispatcher, "db_session", session)
    monkeypatch.setattr(dispatcher.queue, "claim_next", claim)
    monkeypatch.setattr(dispatcher, "_run_lease", run)
    kinds = ("shop_submission", "deposit_submission")
    assert await dispatcher.dispatch_once(
        wait_for=("shop_submission", "9"), kinds=kinds,
    ) == "checked"
    if dispatcher._live_tasks:
        await asyncio.gather(*tuple(dispatcher._live_tasks))
    assert [call.kwargs for call in claim.await_args_list] == [
        {"provider": "toncenter", "kinds": kinds},
        {"provider": "tonapi", "kinds": kinds},
    ]
    assert db.commit.await_count == 1
    assert run.await_count == 2


def test_daily_checkpoint_coalesces_missed_days_and_revisits_late_history():
    day = 86400 * 20000
    first = dispatcher._discovery_state(None, day)
    assert first == {"target": day, "start": day - 86400,
                     "end": day - 86400 + 2700}
    assert dispatcher._discovery_state(json.dumps(first), day) == first
    with pytest.raises(ValueError, match="unfinished"):
        dispatcher._discovery_state(json.dumps(first), day + 86400)
    completed = {"target": day, "start": day, "end": day}
    resumed = dispatcher._discovery_state(json.dumps(completed), day + 3*86400)
    assert resumed["start"] == day - 86400
    assert resumed["end"] == day - 86400 + 2700
    assert resumed["target"] == day + 3*86400


@pytest.mark.asyncio
async def test_daily_saturation_keeps_start_and_resumes_after_restart(monkeypatch):
    from app.crud import scheduler_maintenance_crud as progress

    day = 86400 * 20000
    saved = None
    db = SimpleNamespace(commit=AsyncMock())

    @asynccontextmanager
    async def session():
        yield db

    async def read(_db, key):
        assert key == "scheduler.ton.daily_discovery"
        return SimpleNamespace(scalar_one_or_none=lambda: saved)

    async def cas(_db, key, expected, value):
        nonlocal saved
        assert expected == saved and key == "scheduler.ton.daily_discovery"
        saved = value
        return True

    scan = AsyncMock(side_effect=[
        (False, True), (True, False), (False, False),
    ])
    monkeypatch.setattr(dispatcher, "db_session", session)
    monkeypatch.setattr(progress, "read_ton_provider_progress", read)
    monkeypatch.setattr(progress, "compare_set_ton_provider_progress", cas)
    monkeypatch.setattr(dispatcher, "_check_window", scan)
    assert await dispatcher._daily_positive_slice("toncenter", day) == (False, True)
    first = json.loads(saved)
    assert first["start"] == day - 86400
    assert first["end"] - first["start"] == 1350
    assert await dispatcher._daily_positive_slice("tonapi", day) == (False, True)
    resumed = json.loads(saved)
    assert resumed["start"] == first["end"]
    assert resumed["end"] - resumed["start"] == 2700
    assert await dispatcher._daily_positive_slice("toncenter", day) == (False, False)
    assert json.loads(saved) == resumed


def test_queued_proof_completion_same_slot_still_requires_exact_continuity():
    scope = ProviderScope("mainnet", "tonapi", "0:" + "a"*64, "native")
    first = ProviderProgress(100, 150)
    second = first.complete_window(scope, slot=1800, next_window_end=200)
    with pytest.raises(ValueError):
        second.complete_window(scope, slot=1800, next_window_end=250)
    third = second.complete_window(
        scope, slot=1800, next_window_end=250, queued_slice=True,
    )
    assert third.covered_until == 200 and third.window_start == 200
    assert third.queued_next_window_end(275) == 275
    assert third.queued_next_window_end(250) == 300


def test_slice_admission_leaves_time_for_inflight_request():
    clock = [100.0]
    budget = VerificationSliceBudget.start(lambda: clock[0])
    clock[0] = 137.9
    assert budget.admission_open
    clock[0] = 138.0
    assert not budget.admission_open


def test_direct_technical_reference_distinguishes_same_minute_submissions():
    first = "ebd91bd7-5528-4fbb-84e4-61dc1447f991"
    second = "ebd91bd7-5528-4fbb-84e4-61dc1447f992"
    a = dispatcher._direct_reference(88, first, 100000)
    b = dispatcher._direct_reference(88, second, 100000)
    assert a != b
    assert a == dispatcher._direct_reference(88, first, 100040)
    assert first not in a and second not in b
    assert dispatcher._direct_reference(89, first, 100000) != a
    assert dispatcher._direct_reference(88, None, 100000) == "88:100000"
    assert dispatcher._direct_reference(88, "x"*129, 100001) == "88:100001"


@pytest.mark.asyncio
async def test_finite_scoped_drain_stops_when_queue_empty(monkeypatch):
    db = SimpleNamespace(commit=AsyncMock())

    @asynccontextmanager
    async def session():
        yield db

    monkeypatch.setattr(dispatcher, "db_session", session)
    monkeypatch.setattr(dispatcher.queue, "purge_completed", AsyncMock())
    claim = AsyncMock(return_value=[])
    monkeypatch.setattr(dispatcher, "_claim_and_start", claim)
    broad = AsyncMock()
    monkeypatch.setattr(dispatcher, "seed_scheduler_jobs", broad)
    kinds = ("shop_submission", "deposit_submission")
    await dispatcher.dispatch_scheduler_tick(kinds=kinds, seed=False)
    claim.assert_awaited_once_with(kinds)
    broad.assert_not_awaited()
