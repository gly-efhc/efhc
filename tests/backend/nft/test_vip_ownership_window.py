"""Existing scheduler proof path: stable and actual transfer boundaries."""
from datetime import UTC, datetime
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from app.integrations import vip_ownership_window as ow
from app.integrations.vip_collection_api import SnapshotItem, Transfer
from app.integrations.vip_ownership_evidence import HistoricalNftState
from app.domain.temporal_energy import Interval, WalletPeriod


def addr(c):
    return "0:" + c * 64


def at(second):
    return datetime.fromtimestamp(second, UTC)


def state(owner, lt, digest, seq, second):
    from app.integrations.vip_collection_api import COLLECTION
    return HistoricalNftState(106, COLLECTION, owner, lt, bytes.fromhex(digest * 64),
                              bytes(32), bytes.fromhex(owner[-1] * 64), seq, at(second))


@pytest.mark.asyncio
async def test_stable_state_uses_anchored_boundaries(monkeypatch):
    item = SnapshotItem(addr("1"), 106, addr("a"), addr("a"), False, 10)
    a = state(addr("a"), 10, "a", 100, 1000)
    b = replace(a, masterchain_seqno=101, block_time=at(1010))
    reader = AsyncMock()
    monkeypatch.setattr(ow, "_paced", AsyncMock(side_effect=[{}, {}]))
    values = iter((a, b))
    monkeypatch.setattr(ow, "historical_nft_state", lambda *args, **kw: next(values))
    exact = AsyncMock()
    monkeypatch.setattr(ow, "_exact", exact)
    result = await ow.qualified_item_periods(
        reader, item=item, lower={"seqno": 100}, upper={"seqno": 101}, events=(),
    )
    assert result == (WalletPeriod(addr("a"), Interval(at(1000), at(1010))),)
    assert exact.await_count == 2


@pytest.mark.asyncio
async def test_transfer_closes_at_actual_transaction_time_and_missing_event_fails(monkeypatch):
    item = SnapshotItem(addr("1"), 106, addr("b"), addr("a"), True, 20)
    a, b = state(addr("a"), 10, "a", 100, 1000), state(addr("b"), 20, "b", 101, 1010)
    event = Transfer(item.nft_address, addr("a"), addr("b"), 20, "b" * 64, at(1004))
    reader = AsyncMock()
    monkeypatch.setattr(ow, "_paced", AsyncMock(return_value={}))
    monkeypatch.setattr(ow, "_exact", AsyncMock(return_value=({}, {}, {})))
    monkeypatch.setattr(ow, "account_predecessor", lambda *args: (a.tx_hash, a.tx_lt))
    # verify_finalized_transfer is synchronous.
    calls = []
    monkeypatch.setattr(ow, "verify_finalized_transfer", lambda *args, **kw: calls.append(args[0]))
    def reset():
        values = iter((a, b))
        monkeypatch.setattr(ow, "historical_nft_state", lambda *args, **kw: next(values))
    reset()
    result = await ow.qualified_item_periods(
        reader, item=item, lower={"seqno": 100}, upper={"seqno": 101}, events=(event,),
    )
    assert result == (
        WalletPeriod(addr("a"), Interval(at(1000), at(1004))),
        WalletPeriod(addr("b"), Interval(at(1004), at(1010))),
    )
    assert calls == [event]
    reset()
    with pytest.raises(ValueError, match="unaccounted"):
        await ow.qualified_item_periods(
            reader, item=item, lower={"seqno": 100}, upper={"seqno": 101}, events=(),
        )


@pytest.mark.asyncio
async def test_collection_qualification_accepts_more_than_one_item_batch(monkeypatch):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def reader(**kwargs):
        yield AsyncMock()

    monkeypatch.setattr(ow,"open_toncenter_reader",reader)
    monkeypatch.setattr(ow,"_paced",AsyncMock(side_effect=[
        {"last":{"seqno":103}},
        {"blocks":[{"seqno":100,"gen_utime":1000}]},
        {"blocks":[{"seqno":102,"gen_utime":1010}]},
    ]))
    monkeypatch.setattr(ow,"masterchain_head_seqno",lambda provider,page,**kwargs: page["last"]["seqno"])
    qualified = AsyncMock(return_value=(WalletPeriod(addr("a"),Interval(at(1000),at(1010))),))
    monkeypatch.setattr(ow,"qualified_item_periods",qualified)
    items = tuple(SnapshotItem("0:"+format(i,"064x"),i,addr("a"),addr("a"),False,10)
                  for i in range(130))
    window, ownership = await ow.qualify_collection_window(
        api_key="",start=at(1000),cutoff=at(1010),items=items,events=(),
    )
    assert window == Interval(at(1000),at(1010))
    assert len(ownership)==130 and qualified.await_count==130
    assert all(call.kwargs["lower"]["seqno"]==100 and call.kwargs["upper"]["seqno"]==102
               for call in qualified.await_args_list)
