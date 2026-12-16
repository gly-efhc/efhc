"""Structural NFT evidence tests; no provider or financial mutation."""
import base64
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.integrations.vip_collection_api import COLLECTION, SnapshotItem, Transfer
from app.integrations.vip_ownership_evidence import (
    historical_nft_state, unchanged_owner_candidate, verify_finalized_transfer,
)


def addr(c):
    return "0:" + c * 64


def address_bits(a):
    wc, h = a.split(":")
    return "100" + format(int(wc) & 255, "08b") + format(int(h, 16), "0256b")


def boc(bits, *, content=False):
    length = len(bits)
    if length % 8:
        bits += "1" + "0" * (7 - length % 8)
    data = int(bits, 2).to_bytes(len(bits) // 8, "big") if bits else b""
    cells = bytes((int(content), length // 8 + (length + 7) // 8)) + data
    if content:
        cells += b"\x01\x00\x00"
    raw = bytes.fromhex("b5ee9c72") + bytes((1, 1, 2 if content else 1, 1, 0, len(cells), 0)) + cells
    return base64.b64encode(raw).decode()


def digest(c):
    return base64.b64encode(bytes.fromhex(c * 64)).decode()


def mc(seq, timestamp):
    return {"workchain": -1, "shard": "8000000000000000",
            "global_id": -239, "seqno": seq, "gen_utime": timestamp,
            "root_hash": digest("a"), "file_hash": digest("b")}


def state(item, block, *, lt=None, owner=None):
    return {
        "state": "active",
        "block_id": {**block, "shard": "-9223372036854775808"},
        "last_transaction_id": {"lt": str(item.tx_lt if lt is None else lt), "hash": digest("c")},
        "data": boc(format(item.nft_index, "064b") + address_bits(COLLECTION)
                    + address_bits(owner or item.wallet_address), content=True),
        "code": boc("00000000"),
    }


def test_same_exact_anchor_is_bounded_candidate_not_financial_grant():
    item = SnapshotItem(addr("1"), 106, addr("2"), addr("3"), False, 300)
    a, b = mc(100, 1000), mc(102, 1010)
    start = historical_nft_state(state(item, a), a, item=item)
    end = historical_nft_state(state(item, b), b, item=item)
    owner, left, right = unchanged_owner_candidate(item, start, end)
    assert owner == item.wallet_address
    assert right - left == timedelta(seconds=10)
    # Same current owner but changed LT can hide a round trip.
    with pytest.raises(ValueError, match="uncovered"):
        unchanged_owner_candidate(item, replace(start, tx_lt=299), end)
    with pytest.raises(ValueError, match="uncovered"):
        unchanged_owner_candidate(item, start, replace(end, owner=addr("3")))
    with pytest.raises(ValueError, match="masterchain mismatch"):
        historical_nft_state(state(item, a), b, item=item)


def test_exact_transfer_recipient_finality_and_masterchain_membership():
    t = datetime.fromtimestamp(1000, UTC)
    event = Transfer(addr("1"), addr("2"), addr("3"), 300, "c" * 64, t)
    block = {"workchain": 0, "shard": "8000000000000000", "seqno": 500}
    tx = {
        "hash": digest("c"), "account": event.nft_address,
        "lt": "300", "now": 1000, "finality": "finalized", "emulated": False,
        "mc_block_seqno": 101, "block_ref": block,
        "orig_status": "active", "end_status": "active",
        "description": {"type": "ord", "aborted": False,
                        "compute_ph": {"success": True, "skipped": False},
                        "action": {"success": True, "valid": True}},
        "in_msg": {"source": event.old_wallet_address, "destination": event.nft_address,
                   "message_content": {"body": boc(format(0x5fcc3d14, "032b")
                       + "0" * 64 + address_bits(event.wallet_address) + "00000000")}},
    }
    exact = {"transactions": [tx]}
    blocks = {"blocks": [{**block, "global_id": -239,
                          "root_hash": digest("a"), "file_hash": digest("b")}]}
    assert verify_finalized_transfer(event, exact, blocks, head_seqno=102) == 101
    with pytest.raises(ValueError, match="recipient mismatch"):
        verify_finalized_transfer(replace(event, wallet_address=addr("4")), exact, blocks, head_seqno=102)
    with pytest.raises(ValueError, match="not explicitly finalized"):
        verify_finalized_transfer(event, {"transactions": [tx | {"finality": "pending"}]},
                                  blocks, head_seqno=102)
    with pytest.raises(ValueError, match="not successful"):
        verify_finalized_transfer(event, {"transactions": [tx | {"description": {"type": "ord", "aborted": True}}]},
                                  blocks, head_seqno=102)
