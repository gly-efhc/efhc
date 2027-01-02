"""A bounded positive sweep may confirm exhaustion, never infer it."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.domain.ton_provider_schedule import RequestAdmissionClosed
from app.integrations.ton_sdk_pagination import (
    ProviderScan,
    scan_tonapi,
    scan_toncenter,
)
from app.services import ton_verification_dispatcher as dispatcher


def center_row(lt: int, timestamp: int = 100) -> dict:
    return {"lt": str(lt), "now": timestamp, "hash": str(lt)}


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [1, 1000])
async def test_center_one_page_explicit_empty_confirmation(limit):
    rows = [center_row(4)]
    fetch = AsyncMock(side_effect=[
        {"transactions": rows},
        {"transactions": rows},
        {"transactions": []},
    ])
    result = await scan_toncenter(
        fetch, jetton=False, start_utime=100, end_utime=101,
        limit=limit, max_pages=1, confirm_empty_after_budget=True,
    )
    assert result == ProviderScan(tuple(rows), True, "end_of_history")
    assert fetch.await_args_list[-1].kwargs == {
        "limit": 1, "offset": 0, "start_utime": 100,
        "end_utime": 101, "end_lt": 3,
    }


@pytest.mark.asyncio
async def test_center_nonempty_confirmation_preserves_page_budget():
    rows = [center_row(4)]
    fetch = AsyncMock(side_effect=[
        {"transactions": rows},
        {"transactions": rows},
        {"transactions": [center_row(3)]},
    ])
    result = await scan_toncenter(
        fetch, jetton=False, start_utime=100, end_utime=101,
        limit=1, max_pages=1, confirm_empty_after_budget=True,
    )
    assert result == ProviderScan(tuple(rows), False, "page_budget", 4)
    assert fetch.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("jetton", [False, True])
async def test_api_confirmation_uses_cursor_and_never_consumes_extra(
    jetton,
):
    key = "operations" if jetton else "transactions"
    row = {"lt": "4", "utime": 100}
    first = {key: [row]}
    if jetton:
        first["next_from"] = 4
    for empty in (True, False):
        final = {key: [] if empty else [{"lt": "3", "utime": 100}]}
        fetch = AsyncMock(side_effect=[first, final])
        result = await scan_tonapi(
            fetch, jetton=jetton, since_utime=100, end_utime=101,
            limit=1, max_pages=1, confirm_empty_after_budget=True,
        )
        assert result == ProviderScan(
            (row,), empty,
            "end_of_history" if empty else "page_budget",
            None if empty else 4,
        )
        assert fetch.await_args_list[-1].kwargs == {
            "limit": 1, "before_lt": 4,
        }


@pytest.mark.asyncio
async def test_confirmation_budget_and_empty_cursor_fail_closed():
    first = {"operations": [{"lt": "4", "utime": 100}], "next_from": 4}
    for extra, reason in (
        (RequestAdmissionClosed("cutoff"), "admission_cutoff"),
        ({"operations": [], "next_from": 3}, "empty_with_cursor"),
    ):
        fetch = AsyncMock(side_effect=[first, extra])
        result = await scan_tonapi(
            fetch, jetton=True, since_utime=100, end_utime=101,
            limit=1, max_pages=1, confirm_empty_after_budget=True,
        )
        assert not result.exhausted and result.reason == reason
        assert result.next_before_lt is None


@pytest.mark.asyncio
async def test_one_second_checkpoint_recovers_without_reset(
    monkeypatch,
):
    from app.crud import scheduler_maintenance_crud as progress

    day = 86400 * 20000
    start = day - 2700
    saved = json.dumps({
        "target": day, "start": start, "end": start + 1,
    })
    db = SimpleNamespace(commit=AsyncMock())

    @asynccontextmanager
    async def session():
        yield db

    async def read(_db, key):
        assert key == "scheduler.ton.daily_discovery"
        return SimpleNamespace(scalar_one_or_none=lambda: saved)

    async def cas(_db, key, expected, value):
        nonlocal saved
        assert key == "scheduler.ton.daily_discovery"
        assert expected == saved
        saved = value
        return True

    async def check(_provider, lower, upper):
        assert (lower, upper) == (start, start + 1)
        rows = [center_row(4, timestamp=start)]
        fetch = AsyncMock(side_effect=[
            {"transactions": rows},
            {"transactions": rows},
            {"transactions": []},
        ])
        scan = await scan_toncenter(
            fetch, jetton=False, start_utime=lower, end_utime=upper,
            limit=1, max_pages=1, confirm_empty_after_budget=True,
        )
        return scan.exhausted, scan.reason == "page_budget"

    monkeypatch.setattr(dispatcher, "db_session", session)
    monkeypatch.setattr(progress, "read_ton_provider_progress", read)
    monkeypatch.setattr(
        progress, "compare_set_ton_provider_progress", cas,
    )
    monkeypatch.setattr(dispatcher, "_check_window", check)
    assert await dispatcher._daily_positive_slice(
        "toncenter", day,
    ) == (False, True)
    assert json.loads(saved) == {
        "target": day, "start": start + 1, "end": day,
    }
    assert db.commit.await_count == 1


@pytest.mark.asyncio
async def test_positive_watcher_preserves_data_page_budget(monkeypatch):
    from app.integrations import ton_sdk_incoming
    from app.integrations import ton_sdk_provider_pass as provider
    from app.services import watcher_service as watcher

    wallet = "0:" + "a" * 64
    monkeypatch.setattr(watcher, "TON_MAIN_WALLET", wallet)
    monkeypatch.setattr(
        watcher, "get_settings",
        lambda: SimpleNamespace(TON_NETWORK="mainnet"),
    )
    monkeypatch.setattr(
        ton_sdk_incoming, "configured_jetton_masters",
        lambda: {"EFHC": "0:" + "b" * 64, "USDT": "0:" + "c" * 64},
    )

    @asynccontextmanager
    async def reader(*args, **kwargs):
        yield object()

    monkeypatch.setattr(
        ton_sdk_incoming, "open_provider_reader", reader,
    )
    result = provider.ProviderPass("toncenter")
    result.scans = {
        "native": ProviderScan((), True, "end_of_history"),
        "jetton": ProviderScan((), True, "end_of_history"),
    }
    run = AsyncMock(return_value=result)
    monkeypatch.setattr(provider, "run_provider_pass", run)
    monkeypatch.setattr(
        provider, "resolve_settlement_references",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        watcher, "settle_sdk_verified_observations",
        AsyncMock(return_value={}),
    )
    stats = await watcher.process_incoming_payments(
        SimpleNamespace(), limit=1, since_utime=100, until_utime=101,
        provider_only="toncenter", positive_only=True,
    )
    assert watcher.watcher_retry_error(stats) is None
    assert run.await_args.kwargs["confirm_empty_after_budget"] is True
    assert run.await_args.kwargs["max_pages"] == 1
    assert run.await_args.kwargs["limit"] == 1
