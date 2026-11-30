"""Provider pagination and read-only comparison regression contracts."""
import base64
from unittest.mock import AsyncMock

import pytest

from app.integrations.ton_sdk_evidence import (
    jetton_observation, native_observation, same_native_observation,
    decoded_native_memo, trace_transaction,
)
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
async def test_toncenter_seek_and_boundary_ties():
    a = {"transaction_lt": "12", "transaction_now": 110, "transaction_hash": "a"}
    tie = {**a, "transaction_hash": "c"}
    b = {"transaction_lt": "11", "transaction_now": 100, "transaction_hash": "b"}
    fetch = AsyncMock(side_effect=[
        {"jetton_transfers": [a]}, {"jetton_transfers": [tie, a]},
        {"jetton_transfers": [b]}, {"jetton_transfers": [b]},
        {"jetton_transfers": []},
    ])
    result = await scan_toncenter(fetch, jetton=True, start_utime=90,
                                  end_utime=120, limit=1, max_pages=3)
    assert result.exhausted and result.records == (a, tie, b)
    assert all(call.kwargs["offset"] == 0 and call.kwargs["end_utime"] == 120
               for call in fetch.await_args_list)
    assert [call.kwargs.get("end_lt") for call in fetch.await_args_list] == [None, 12, 11, 11, 10]
    assert fetch.await_args_list[1].kwargs["start_lt"] == 12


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


def _native_rows():
    sender, receiver = ("0:" + x * 64 for x in "12")
    tx, msg = bytes(range(32)), bytes(reversed(range(32)))
    a = {
        "hash": tx.hex(), "lt": 12, "utime": 100,
        "account": {"address": receiver}, "success": True, "aborted": False,
        "in_msg": {"hash": msg.hex(), "msg_type": "int_msg",
                   "source": {"address": sender}, "destination": {"address": receiver},
                   "value": 7, "bounced": False},
    }
    b = {
        "hash": base64.b64encode(tx).decode(), "lt": "12", "now": 100,
        "account": receiver, "description": {"aborted": False}, "emulated": False,
        "in_msg": {"hash": base64.b64encode(msg).decode(), "source": sender,
                   "destination": receiver, "value": "7", "bounced": False},
    }
    return a, b, receiver


def test_native_atomic_units_and_binary_identity():
    a, b, receiver = _native_rows()
    x = native_observation("tonapi", a, expected_account=receiver)
    y = native_observation("toncenter", b, expected_account=receiver)
    assert x.atomic == y.atomic == 7
    assert x.source_hash != y.source_hash
    assert same_native_observation(x, y)
    assert not same_native_observation(x, x)


@pytest.mark.parametrize("field,value", [
    ("value", 0), ("value", 0.1), ("value", True), ("value", "1.5"),
    ("source", None), ("destination", "0:" + "3" * 64),
    ("bounced", True), ("bounced", None), ("hash", "trace-id"),
])
def test_native_invalid_message_rejected(field, value):
    a, b, receiver = _native_rows()
    for provider, row in (("tonapi", a), ("toncenter", b)):
        row["in_msg"][field] = value
        with pytest.raises(ValueError):
            native_observation(provider, row, expected_account=receiver)


@pytest.mark.parametrize("provider,field,value", [
    ("tonapi", "success", False), ("tonapi", "aborted", True),
    ("tonapi", "utime", None), ("toncenter", "now", None),
    ("toncenter", "description", {}), ("toncenter", "emulated", True),
])
def test_native_invalid_transaction_rejected(provider, field, value):
    a, b, receiver = _native_rows()
    row = a if provider == "tonapi" else b
    row[field] = value
    with pytest.raises(ValueError):
        native_observation(provider, row, expected_account=receiver)


def test_native_conflict_is_not_equivalence():
    a, b, receiver = _native_rows()
    b["in_msg"]["value"] = "8"
    assert not same_native_observation(
        native_observation("tonapi", a, expected_account=receiver),
        native_observation("toncenter", b, expected_account=receiver),
    )


@pytest.mark.parametrize("provider,message", [
    ("tonapi", {"decoded_op_name": "text_comment", "decoded_body": {"text": "EFHC:GID:1234567890"}}),
    ("toncenter", {"message_content": {"decoded": {"type": "text_comment", "comment": "EFHC:GID:1234567890"}}}),
])
def test_typed_memo(provider, message):
    assert decoded_native_memo(provider, message) == "EFHC:GID:1234567890"


@pytest.mark.parametrize("provider,message", [
    ("tonapi", {"decoded_body": {"text": "EFHC:GID:1234567890"}}),
    ("toncenter", {"message_content": {"decoded": {"type": "binary_comment", "comment": "EFHC:GID:1234567890"}}}),
])
def test_unknown_payload_is_not_memo(provider, message):
    assert decoded_native_memo(provider, message) is None


def test_malformed_typed_comment_rejected():
    with pytest.raises(ValueError):
        decoded_native_memo("tonapi", {"decoded_op_name": "text_comment", "decoded_body": {"text": 123}})


def test_trace_membership_is_exact():
    h = "12" * 32
    tx = {"hash": h}
    assert trace_transaction("tonapi", {"transaction": tx}, h) == tx
    assert trace_transaction("toncenter", {"traces": [{"is_incomplete": False, "transactions": {h: tx}}]}, h) == tx
    with pytest.raises(ValueError):
        trace_transaction("tonapi", {"transaction": tx}, "34" * 32)


@pytest.mark.parametrize("trace", [
    {"is_incomplete": True}, {}, {"is_incomplete": False, "warning": "partial"},
])
def test_incomplete_center_trace_rejected(trace):
    with pytest.raises(ValueError):
        trace_transaction("toncenter", {"traces": [trace]}, "12" * 32)


def test_duplicate_and_emulated_trace_rejected():
    h = "12" * 32
    tx = {"hash": h}
    with pytest.raises(ValueError):
        trace_transaction("tonapi", {"transaction": tx, "children": [{"transaction": tx}]}, h)
    with pytest.raises(ValueError):
        trace_transaction("tonapi", {"transaction": tx, "emulated": True}, h)


@pytest.mark.asyncio
async def test_tonapi_cursor_candidate_can_resume():
    fetch = AsyncMock(return_value={"operations": [{"lt": 12, "utime": 100}], "next_from": 12})
    first = await scan_tonapi(fetch, jetton=True, since_utime=0, limit=1, max_pages=1)
    assert not first.exhausted and first.next_before_lt == 12
    second_fetch = AsyncMock(return_value={"operations": [{"lt": 11, "utime": 99}], "next_from": None})
    second = await scan_tonapi(second_fetch, jetton=True, since_utime=0, limit=1, max_pages=1,
                              resume_before_lt=first.next_before_lt)
    assert second.exhausted and second.records[0]["lt"] == 11
    assert second_fetch.await_args.kwargs["before_lt"] == 12


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["tonapi", "toncenter"])
@pytest.mark.parametrize("failure", ["network", "schema"])
async def test_later_page_failure_retains_prior_records(provider, failure):
    first = ({"operations": [{"lt": 12, "utime": 110}], "next_from": 12}
             if provider == "tonapi" else
             {"jetton_transfers": [{"transaction_lt": "12", "transaction_now": 110,
                                    "transaction_hash": "a"}]})
    fetch = AsyncMock(side_effect=[first, RuntimeError("synthetic") if failure == "network" else {}])
    if provider == "tonapi":
        result = await scan_tonapi(fetch, jetton=True, since_utime=90,
                                   limit=1, max_pages=3)
    else:
        result = await scan_toncenter(fetch, jetton=True, start_utime=90,
                                      end_utime=120, limit=1, max_pages=3)
    assert not result.exhausted
    assert result.reason.startswith("page_error:")
    assert len(result.records) == 1
    assert result.next_before_lt is None


@pytest.mark.asyncio
async def test_pagination_cancellation_propagates():
    import asyncio
    fetch = AsyncMock(side_effect=[
        {"operations": [{"lt": 12, "utime": 110}], "next_from": 12},
        asyncio.CancelledError(),
    ])
    with pytest.raises(asyncio.CancelledError):
        await scan_tonapi(fetch, jetton=True, since_utime=90,
                          limit=1, max_pages=3)
