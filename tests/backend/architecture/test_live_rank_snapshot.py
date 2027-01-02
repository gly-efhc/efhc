"""Live leaderboard epoch isolation; no production account reads or writes."""
import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.crud.temporal_energy_projection import _LIVE_RANK_SNAPSHOT_SQL
from app.services import ranks_live_service as live


def snapshot(at, values):
    builder = live._SnapshotBuilder()
    for gid, rank, score in values:
        builder.add(gid, rank, Decimal(score))
    return builder.freeze(at)


AT = datetime(2027, 1, 2, 12, tzinfo=UTC)
VALUES = [
    (4, 1, "0.00062461"),
    (1, 2, "0.00000000"),
    (2, 2, "0.00000000"),
    (3, 2, "0.00000000"),
    (5, 2, "0.00000000"),
]


@pytest.mark.asyncio
async def test_one_shared_snapshot_per_minute_and_no_idle_work():
    tick = [0.0]
    cache = live.LiveRankCache(clock=lambda: tick[0])
    first = snapshot(AT, VALUES)
    second = snapshot(AT + timedelta(seconds=60), [
        (4, 1, "0.00070000"), (1, 2, "0.00001000"),
        (2, 3, "0.00000000"), (3, 3, "0.00000000"),
        (5, 3, "0.00000000"),
    ])
    entered = asyncio.Event()
    release = asyncio.Event()
    attempts = []

    async def load():
        attempts.append(tick[0])
        if len(attempts) == 1:
            entered.set()
            await release.wait()
            return first
        return second

    tasks = [
        asyncio.create_task(cache.get(load, refresh=True))
        for _ in range(12)
    ]
    await entered.wait()
    assert len(attempts) == 1
    release.set()
    assert all(value is first for value in await asyncio.gather(*tasks))
    tick[0] = 59.9
    assert await cache.get(load, refresh=True) is first
    tick[0] = 60.0
    # No task/reprojection just because the minimum interval elapsed.
    assert len(attempts) == 1
    assert await cache.get(load, refresh=False) is first
    assert len(attempts) == 1
    assert await cache.get(load, refresh=True) is second
    assert attempts == [0.0, 60.0]


@pytest.mark.asyncio
async def test_hourly_lock_busy_and_failed_refresh_do_not_fabricate_ranks():
    tick = [0.0]
    cache = live.LiveRankCache(clock=lambda: tick[0])
    first = snapshot(AT, VALUES)
    busy = AsyncMock(return_value=None)
    with pytest.raises(live.RankSnapshotUnavailable):
        await cache.get(busy, refresh=True)
    tick[0] = 1.9
    with pytest.raises(live.RankSnapshotUnavailable):
        await cache.get(busy, refresh=True)
    busy.assert_awaited_once()
    tick[0] = 2
    assert await cache.get(AsyncMock(return_value=first), refresh=True) is first
    tick[0] = 61.9
    assert await cache.get(busy, refresh=True) is first
    busy.assert_awaited_once()
    tick[0] = 62
    assert await cache.get(busy, refresh=True) is first
    tick[0] = 64
    failed = AsyncMock(side_effect=ValueError("bad projection"))
    with pytest.raises(live.RankSnapshotUnavailable):
        await cache.get(failed, refresh=True)
    # Cursor continuation retains one coherent epoch, not a partial refresh.
    assert await cache.get(failed, refresh=False) is first
    with pytest.raises(live.RankSnapshotUnavailable):
        await cache.get(failed, refresh=True)
    failed.assert_awaited_once()


@pytest.mark.asyncio
async def test_cancelled_global_attempt_is_conservatively_throttled():
    tick = [0.0]
    cache = live.LiveRankCache(clock=lambda: tick[0])
    first = snapshot(AT, VALUES)
    entered = asyncio.Event()

    async def load():
        entered.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(cache.get(load, refresh=True))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    replacement = AsyncMock(return_value=first)
    with pytest.raises(live.RankSnapshotUnavailable):
        await cache.get(replacement, refresh=True)
    replacement.assert_not_awaited()
    tick[0] = 60
    assert await cache.get(replacement, refresh=True) is first


def test_snapshot_exact_d8_equal_rank_order_and_immutability():
    result = snapshot(AT, VALUES)
    assert list(result.gids) == [4, 1, 2, 3, 5]
    assert list(result.ranks) == [1, 2, 2, 2, 2]
    assert result.score(0) == "0.00062461"
    assert result.score(1) == "0.00000000"
    assert result.positions[4] == 0
    assert result.gids.readonly and result.ranks.readonly
    with pytest.raises(TypeError):
        result.positions[4] = 1
    with pytest.raises(ValueError):
        snapshot(AT, [(1, 1, "0"), (2, 1, "0.000000001")])
    with pytest.raises(ValueError):
        snapshot(AT, [(2, 1, "1"), (1, 1, "1")])
    with pytest.raises(ValueError):
        snapshot(AT, [(1, 1, "1"), (2, 3, "0")])
    large = snapshot(AT, [(1, 1, "1234567890123456789012.12345678")])
    assert large.score(0) == "1234567890123456789012.12345678"


@pytest.mark.asyncio
async def test_my_rank_top_and_manual_pages_share_epoch(monkeypatch):
    first = snapshot(AT, VALUES)
    second = snapshot(AT + timedelta(seconds=60), [
        (4, 1, "0.00070000"), (1, 2, "0.00001000"),
        (2, 3, "0"), (3, 3, "0"), (5, 3, "0"),
    ])
    current = [first]
    refreshes = []

    async def current_snapshot(*, refresh=True):
        refreshes.append(refresh)
        return current[0]

    monkeypatch.setattr(live, "_current_snapshot", current_snapshot)
    monkeypatch.setattr(
        live, "resolve_nonfinancial_read_owner",
        AsyncMock(return_value=SimpleNamespace(global_id=2)),
    )

    async def profiles(db, ids):
        return [(gid, str(gid), False) for gid in reversed(ids)]

    mock_profiles = AsyncMock(side_effect=profiles)
    monkeypatch.setattr(live.crud, "read_live_rank_profiles", mock_profiles)
    db = Mock()
    me, top, meta, cursor = await live.get_my_plus_top(
        db, global_id=2, limit=2
    )
    assert (me.global_id, me.rank, me.total_kwh) == (2, 2, "0.00000000")
    assert [(x.global_id, x.rank, x.total_kwh) for x in top] == [
        (4, 1, "0.00062461"), (1, 2, "0.00000000")
    ]
    assert meta == first.meta and cursor
    assert live.decode_cursor(cursor)["v"] == 2
    legacy = live.encode_cursor({"pos": 2, "global_id": 1})
    stale_legacy, legacy_meta, legacy_cursor = await live.list_top_page(
        db, limit=2, cursor=legacy
    )
    assert stale_legacy == [] and legacy_meta == first.meta
    assert legacy_cursor is None
    rows, next_meta, next_cursor = await live.list_top_page(
        db, limit=2, cursor=cursor
    )
    assert next_meta == first.meta
    assert [x.global_id for x in rows] == [2, 3]
    assert next_cursor
    context, context_meta, after, before = await live.get_user_rank_context(
        db, global_id=2, radius=1
    )
    assert context_meta == first.meta
    assert [x.global_id for x in context] == [1, 2, 3]
    assert after and before
    earlier, _, earlier_cursor = await live.list_top_page(
        db, limit=2, cursor=before
    )
    assert [x.global_id for x in earlier] == [4] and earlier_cursor is None
    current[0] = second
    previous_calls = mock_profiles.await_count
    stale, stale_meta, stale_cursor = await live.list_top_page(
        db, limit=2, cursor=cursor
    )
    assert stale == [] and stale_cursor is None and stale_meta == second.meta
    assert mock_profiles.await_count == previous_calls
    me, top, meta, _ = await live.get_my_plus_top(db, global_id=2, limit=2)
    assert me.rank == 3 and meta == second.meta
    assert refreshes == [True, False, False, True, False, False, True]


class _Stream:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.close = AsyncMock()

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self.rows)
        except StopIteration:
            raise StopAsyncIteration


@pytest.mark.asyncio
@pytest.mark.parametrize("valid,locked", [(True, True), (False, True), (True, False)])
async def test_live_loader_uses_hourly_lock_and_releases_read_transaction(
    monkeypatch, valid, locked
):
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    marker = Mock()
    marker.scalar_one_or_none.return_value = locked
    lock = AsyncMock(return_value=marker)
    stream = _Stream([(valid, 4, Decimal("0.00062461"), 1)])
    fetch = AsyncMock(return_value=stream)

    @asynccontextmanager
    async def session():
        yield db

    monkeypatch.setattr(live, "db_session", session)
    monkeypatch.setattr(live.crud, "try_advisory_xact_lock", lock)
    monkeypatch.setattr(live.crud, "stream_current_rank_snapshot", fetch)
    if valid and locked:
        result = await live._load_live_snapshot()
        assert result.score(0) == "0.00062461"
    elif locked:
        with pytest.raises(ValueError):
            await live._load_live_snapshot()
    else:
        assert await live._load_live_snapshot() is None
    lock.assert_awaited_once_with(db, live.ADVISORY_LOCK_KEY)
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()
    if locked:
        fetch.assert_awaited_once()
        stream.close.assert_awaited_once()
    else:
        fetch.assert_not_awaited()
    sql = str(_LIVE_RANK_SNAPSHOT_SQL)
    assert "DENSE_RANK() OVER (ORDER BY score DESC)" in sql
    assert "LEFT JOIN ranked r ON g.valid" in sql
    assert "UPDATE efhc_core.users" not in sql
