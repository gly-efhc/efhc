from datetime import UTC, datetime
import base64

import pytest

from app.integrations.vip_collection_api import (
    COLLECTION, parse_snapshot, parse_transfers,
)
from app.services.vip_collection_monitor import _progress


def addr(char):
    return "0:" + char * 64


def item(index, owner="a", *, sale=False):
    return {
        "address": addr(str(index + 1)), "index": str(index),
        "collection_address": COLLECTION,
        "collection": {"address": COLLECTION, "next_item_index": "2"},
        "init": True, "owner_address": addr(owner), "real_owner": addr("b"),
        "on_sale": sale, "last_transaction_lt": "900",
    }


def event(**changes):
    raw = {
        "nft_address": addr("1"), "nft_collection": COLLECTION,
        "transaction_aborted": False, "old_owner": addr("a"),
        "new_owner": addr("b"), "transaction_lt": "899",
        "transaction_hash": base64.b64encode(b"a" * 32).decode(),
        "transaction_now": 100,
    }
    raw.update(changes)
    return raw


def test_current_and_reported_owner_remain_distinct():
    rows = parse_snapshot([item(0, sale=True), item(1)])
    assert rows[0].wallet_address == addr("a")
    assert rows[0].reported_real_owner == addr("b")
    assert rows[0].on_sale is True


@pytest.mark.parametrize("rows", [[], [item(0)], [item(0), item(0)],
                                  [item(0), item(1) | {"init": False}]])
def test_incomplete_or_invalid_collection_is_not_absence(rows):
    with pytest.raises(ValueError):
        parse_snapshot(rows)


def test_transfer_timestamp_and_hash_are_exact():
    result = parse_transfers([event()], start_utime=0, end_utime=100)
    assert result[0].effective_at == datetime.fromtimestamp(100, UTC)
    assert result[0].tx_hash == (b"a" * 32).hex()
    assert result[0].tx_lt == 899


def test_aborted_transfer_cannot_be_ownership_evidence():
    assert parse_transfers([event(transaction_aborted=True)], start_utime=0, end_utime=100) == ()


@pytest.mark.parametrize("rows", [[event(), event()], [event(transaction_now=101)],
                                  [event(nft_collection=addr("c"))]])
def test_inconsistent_transfers_fail_closed(rows):
    with pytest.raises(ValueError):
        parse_transfers(rows, start_utime=0, end_utime=100)


def test_cursor_is_never_financial_coverage():
    assert _progress(None) == 0
    assert _progress('{"kind":"observation_only","observed_through":100}') == 100
    with pytest.raises(ValueError):
        _progress('{"kind":"coverage","observed_through":100}')


@pytest.mark.asyncio
async def test_collection_pacing_retries_only_throttle(monkeypatch):
    from unittest.mock import AsyncMock
    from app.integrations import vip_collection_api as api

    class ToncenterTooManyRequestsError(Exception):
        pass

    sleep = AsyncMock()
    monkeypatch.setattr(api.asyncio, "sleep", sleep)
    read = AsyncMock(side_effect=[ToncenterTooManyRequestsError(), {"ok": True}])
    assert await api.paced_collection_read(read, "arg") == {"ok": True}
    assert read.await_count == 2
    assert [call.args[0] for call in sleep.await_args_list] == [2.0, 3.0]
    read = AsyncMock(side_effect=ValueError("invalid evidence"))
    with pytest.raises(ValueError):
        await api.paced_collection_read(read)
    assert read.await_count == 1
    read = AsyncMock(side_effect=ToncenterTooManyRequestsError())
    with pytest.raises(ToncenterTooManyRequestsError):
        await api.paced_collection_read(read)
    assert read.await_count == 4


def test_collection_metadata_preserves_explicit_number_not_index():
    from app.integrations.vip_collection_api import _numbered_rows

    rows = [item(0), item(1)]
    def attrs(n):
        return [{"trait_type": "NFT Number", "value": n}]

    page_metadata = {
        addr("1").upper(): {
            "is_indexed": True, "token_info": [
                {"type": "nft_items", "extra": {"attributes": attrs("0912")}},
            ],
        },
        addr("2"): {
            "is_indexed": True, "token_info": [
                {"type": "nft_items", "extra": {"attributes": attrs("0913")}},
            ],
        },
    }
    snapshot = parse_snapshot(_numbered_rows(rows, page_metadata))
    assert [(x.nft_index, x.number, x.number_status) for x in snapshot] == [
        (0, "0912", "explicit"), (1, "0913", "explicit"),
    ]
    assert snapshot[0].wallet_address == addr("a")


@pytest.mark.parametrize("metadata, content, expected", [
    ({}, {}, "missing"),
    ({"is_indexed": False, "token_info": [{"type": "nft_items", "extra": {"attributes": [
        {"trait_type": "NFT Number", "value": "0912"},
    ]}}]}, {}, "missing"),
    ({"is_indexed": True, "token_info": [{"type": "nft_items", "extra": {"attributes": [
        {"trait_type": "NFT Number", "value": 912},
    ]}}]}, {}, "invalid"),
    ({"is_indexed": True, "token_info": [{"type": "nft_items", "extra": {"attributes": [
        {"trait_type": "NFT Number", "value": "0912"},
        {"trait_type": "NFT Number", "value": "0912"},
    ]}}]}, {}, "invalid"),
    ({"is_indexed": True, "token_info": [{"type": "nft_items", "extra": {"attributes": [
        {"trait_type": "NFT Number", "value": "0912"},
    ]}}]}, {"attributes": [{"trait_type": "NFT Number", "value": "0913"}]}, "invalid"),
])
def test_missing_or_ambiguous_metadata_does_not_erase_ownership(metadata, content, expected):
    from app.integrations.vip_collection_api import _numbered_rows

    rows = [item(0) | {"content": content}, item(1)]
    snapshot = parse_snapshot(_numbered_rows(rows, {addr("1"): metadata}))
    assert snapshot[0].number is None
    assert snapshot[0].number_status == expected
    assert snapshot[0].wallet_address == addr("a")


@pytest.mark.asyncio
async def test_collection_snapshot_reuses_metadata_from_existing_page(monkeypatch):
    from unittest.mock import AsyncMock
    from app.integrations import vip_collection_api as api

    page = {
        "nft_items": [item(0), item(1)],
        "metadata": {
            addr("1"): {"is_indexed": True, "token_info": [{
                "type": "nft_items", "extra": {"attributes": [
                    {"trait_type": "NFT Number", "value": "0920"},
                ]},
            }]},
        },
    }
    read = AsyncMock(return_value=page)
    monkeypatch.setattr(api, "paced_collection_read", read)
    rows = await api._pages(AsyncMock(), "nft_items")
    result = parse_snapshot(rows)
    assert result[0].number == "0920"
    assert result[1].number_status == "missing"
    assert read.await_count == 1
