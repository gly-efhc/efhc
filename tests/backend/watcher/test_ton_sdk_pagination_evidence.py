"""Provider pagination and read-only comparison regression contracts."""
import base64
from unittest.mock import AsyncMock

import pytest

from app.integrations.ton_sdk_evidence import jetton_observation
from app.integrations.ton_sdk_pagination import scan_tonapi, scan_toncenter


@pytest.mark.asyncio
async def test_tonapi_follows_cursor_and_preserves_atomic_amount():
    fetch = AsyncMock(side_effect=[
        {"operations": [{"lt": 12, "utime": 100, "amount": "9007199254740993"}],
         "next_from": 12},
        {"operations": [{"lt": 11, "utime": 90}], "next_from": None},
    ])
    result = await scan_tonapi(fetch, jetton=True, since_utime=95,
                               limit=1, max_pages=3)
    assert result.exhausted
    assert len(result.records) == 1
    assert result.records[0]["amount"] == "9007199254740993"
    assert fetch.await_args_list[1].kwargs == {"limit": 1, "before_lt": 12}


@pytest.mark.asyncio
async def test_tonapi_cursor_stall_is_partial():
    fetch = AsyncMock(side_effect=[
        {"operations": [{"lt": 12, "utime": 100}], "next_from": 12},
        {"operations": [{"lt": 11, "utime": 90}], "next_from": 12},
    ])
    result = await scan_tonapi(fetch, jetton=True, since_utime=0,
                               limit=1, max_pages=3)
    assert not result.exhausted
    assert result.reason == "nondecreasing_cursor"


@pytest.mark.asyncio
async def test_tonapi_budget_not_success():
    fetch = AsyncMock(return_value={
        "operations": [{"lt": 12, "utime": 100}], "next_from": 12,
    })
    result = await scan_tonapi(fetch, jetton=True, since_utime=0,
                               limit=1, max_pages=1)
    assert not result.exhausted
    assert result.reason == "page_budget"


@pytest.mark.asyncio
async def test_toncenter_offsets_and_stable_bounds():
    fetch = AsyncMock(side_effect=[
        {"jetton_transfers": [{"transaction_lt": "12",
            "transaction_now": 110, "transaction_hash": "a"}]},
        {"jetton_transfers": [{"transaction_lt": "11",
            "transaction_now": 100, "transaction_hash": "b"}]},
        {"jetton_transfers": []},
    ])
    result = await scan_toncenter(fetch, jetton=True, start_utime=90,
                                  end_utime=120, limit=2, max_pages=3)
    assert result.exhausted and len(result.records) == 2
    assert [call.kwargs["offset"] for call in fetch.await_args_list] == [0, 1, 2]
    assert all(call.kwargs["end_utime"] == 120 for call in fetch.await_args_list)


@pytest.mark.asyncio
async def test_toncenter_repeated_page_is_partial():
    fetch = AsyncMock(return_value={"transactions": [
        {"lt": "12", "now": 110, "hash": "a"},
    ]})
    result = await scan_toncenter(fetch, jetton=False, start_utime=90,
                                  end_utime=120, limit=1, max_pages=3)
    assert not result.exhausted and result.reason == "unstable_window"


@pytest.mark.asyncio
async def test_missing_page_is_not_empty():
    with pytest.raises(ValueError):
        await scan_toncenter(AsyncMock(return_value={}), jetton=True,
                              start_utime=90, end_utime=120, limit=1, max_pages=1)


def _jetton_rows():
    source, dest, master = ("0:" + x * 64 for x in "123")
    identity = bytes(range(32))
    common = {"amount": "9007199254740993"}
    return (
        {**common, "source": {"address": source}, "destination": {"address": dest},
         "jetton": {"address": master}, "transaction_hash": identity.hex(),
         "lt": 12, "utime": 100},
        {**common, "source": source, "destination": dest, "jetton_master": master,
         "transaction_hash": base64.b64encode(identity).decode(),
         "transaction_lt": "12", "transaction_now": 100},
    )


def test_provider_identity_comparison_does_not_rewrite_source_hash():
    a, b = _jetton_rows()
    x, y = jetton_observation("tonapi", a), jetton_observation("toncenter", b)
    assert x.hash_binary == y.hash_binary
    assert x.source_hash != y.source_hash
    assert x.atomic == y.atomic == 9007199254740993
    assert (x.source, x.destination, x.master, x.utime, x.lt) == (
        y.source, y.destination, y.master, y.utime, y.lt,
    )


@pytest.mark.parametrize("field,value", [
    ("destination", None), ("utime", None), ("amount", "1.5"),
    ("amount", 1.0), ("amount", True), ("transaction_hash", "trace-id"),
])
def test_missing_or_invalid_evidence_is_rejected(field, value):
    a, _ = _jetton_rows()
    a[field] = value
    with pytest.raises(ValueError):
        jetton_observation("tonapi", a)
