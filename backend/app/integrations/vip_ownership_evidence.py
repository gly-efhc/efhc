(
    'Cross-check collection observations against exact TON '
    'account/transaction evidence.\n\nThese bounded parsers use the '
    'existing SDK evidence and ordinary BoC decoder.\nA node-reported '
    'historical state is not an authenticated state proof. This\n'
    'module does not grant financial coverage or change account VIP.\n'
)

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.integrations.ton_jetton_body import (
    MAX_BOC_BYTES,
    _body_bytes,
    _cells,
    _ordinary_commitments,
    _Slice,
)
from app.integrations.ton_sdk_evidence import (
    hash_bytes,
    toncenter_block_membership,
)
from app.integrations.ton_sdk_pagination import unsigned_int
from app.integrations.vip_collection_api import (
    COLLECTION,
    SnapshotItem,
    Transfer,
)
from app.lib.ton_address import canonicalize_ton_address


@dataclass(frozen=True)
class HistoricalNftState:
    index: int
    collection: str
    owner: str
    tx_lt: int
    tx_hash: bytes
    code_hash: bytes
    data_hash: bytes
    masterchain_seqno: int
    block_time: datetime


def _boc(value: object):
    if not isinstance(value, str) or len(value) > 4 * (
        (MAX_BOC_BYTES + 2) // 3
    ):
        raise ValueError("invalid NFT state BoC")
    return _cells(base64.b64decode(value, validate=True))


def historical_nft_state(
    page: dict[str, Any],
    masterchain_block: dict[str, Any],
    *,
    item: SnapshotItem,
) -> HistoricalNftState:
    (
        'Validate the node-reported initialized NFT data at a '
        "requested MC block.\n\n    The EFHC collection's initialized "
        'item stores uint64 index, collection\n    and direct owner '
        'addresses, then one individual-content reference.\n    '
        'Unsupported storage layouts fail closed. Compare the response '
        "block\n    hashes and requested block, not the node's "
        'response/sync timestamp.\n    '
    )
    block = page.get("block_id")
    if not isinstance(block, dict) or page.get("state") != "active":
        raise ValueError("missing active historical NFT state")
    seq = unsigned_int(masterchain_block.get("seqno"))
    if (
        masterchain_block.get("workchain") != -1
        or masterchain_block.get("global_id") != -239
        or masterchain_block.get("shard") != "8000000000000000"
        or block.get("workchain") != -1
        or str(block.get("shard"))
        not in ("-9223372036854775808", "8000000000000000")
        or unsigned_int(block.get("seqno")) != seq
        or not seq
        or hash_bytes(block.get("root_hash"))
        != hash_bytes(masterchain_block.get("root_hash"))
        or hash_bytes(block.get("file_hash"))
        != hash_bytes(masterchain_block.get("file_hash"))
    ):
        raise ValueError("NFT historical state masterchain mismatch")
    data_cells = _boc(page.get("data"))
    part = _Slice(data_cells)
    index = part.uint(64)
    collection, owner = part.address(), part.address()
    if (
        index != item.nft_index
        or collection != COLLECTION
        or owner is None
        or part.bits
        or len(part.refs) != 1
    ):
        raise ValueError("NFT historical storage identity mismatch")
    last = page.get("last_transaction_id")
    if not isinstance(last, dict):
        raise ValueError("missing NFT account transaction anchor")
    lt = unsigned_int(last.get("lt"))
    if not 0 < lt < 2**64:
        raise ValueError("invalid NFT account anchor LT")
    return HistoricalNftState(
        index,
        collection,
        owner,
        lt,
        hash_bytes(last.get("hash")),
        _ordinary_commitments(_boc(page.get("code")))[0][0],
        _ordinary_commitments(data_cells)[0][0],
        seq,
        datetime.fromtimestamp(
            unsigned_int(masterchain_block.get("gen_utime")), UTC
        ),
    )


def verify_finalized_transfer(
    event: Transfer,
    exact: dict[str, Any],
    member_blocks: dict[str, Any],
    *,
    head_seqno: int,
) -> int:
    (
        'Match one normalized NFT event to the exact successful TEP-62 '
        'transfer.\n\n    The source and new owner come from the '
        "actual inbound message, not the\n    marketplace's reported "
        'beneficial owner or a decoded display label.\n    This '
        'verifies the transition candidate, not the complete account '
        'history.\n    '
    )
    rows = exact.get("transactions")
    if (
        not isinstance(rows, list)
        or len(rows) != 1
        or not isinstance(rows[0], dict)
    ):
        raise ValueError("missing exact NFT transfer")
    tx = rows[0]
    if (
        hash_bytes(tx.get("hash")) != hash_bytes(event.tx_hash)
        or canonicalize_ton_address(tx.get("account"))
        != event.nft_address
        or unsigned_int(tx.get("lt")) != event.tx_lt
        or datetime.fromtimestamp(unsigned_int(tx.get("now")), UTC)
        != event.effective_at
        or tx.get("orig_status") != "active"
        or tx.get("end_status") != "active"
    ):
        raise ValueError("NFT transfer transaction identity mismatch")
    desc = tx.get("description")
    if (
        not isinstance(desc, dict)
        or desc.get("type") != "ord"
        or desc.get("aborted") is not False
    ):
        raise ValueError("NFT transfer not successful")
    compute, action = desc.get("compute_ph"), desc.get("action")
    if (
        not isinstance(compute, dict)
        or compute.get("success") is not True
        or compute.get("skipped") is not False
        or not isinstance(action, dict)
        or action.get("success") is not True
        or action.get("valid") is not True
    ):
        raise ValueError("NFT transfer execution not successful")
    message = tx.get("in_msg")
    if (
        not isinstance(message, dict)
        or canonicalize_ton_address(message.get("source"))
        != event.old_wallet_address
        or canonicalize_ton_address(message.get("destination"))
        != event.nft_address
    ):
        raise ValueError("NFT transfer message owner mismatch")
    part = _Slice(_cells(_body_bytes("toncenter", message)))
    if part.uint(32) != 0x5FCC3D14:
        raise ValueError("NFT transfer opcode mismatch")
    part.uint(64)
    if part.address() != event.wallet_address:
        raise ValueError("NFT transfer recipient mismatch")
    return toncenter_block_membership(
        tx,
        exact,
        member_blocks,
        network="mainnet",
        head_seqno=head_seqno,
    )


def unchanged_owner_candidate(
    item: SnapshotItem,
    start: HistoricalNftState,
    end: HistoricalNftState,
) -> tuple[str, datetime, datetime]:
    (
        'Same exact account anchor and state over a finite window.\n\n '
        '   Deliberately returns a candidate, not a financial '
        'Interval. Independent\n    qualification of both historical '
        'account anchors is still required.\n    A changed LT/hash, '
        'even with the same ending owner, must be reconciled\n    '
        'through the complete account chain (including A->B->A).\n    '
    )
    if (
        start.masterchain_seqno >= end.masterchain_seqno
        or start.block_time >= end.block_time
        or start.index != item.nft_index
        or end.index != item.nft_index
        or start.collection != COLLECTION
        or end.collection != COLLECTION
        or start.owner != item.wallet_address
        or end.owner != item.wallet_address
        or start.tx_lt != end.tx_lt
        or end.tx_lt != item.tx_lt
        or start.tx_hash != end.tx_hash
        or start.data_hash != end.data_hash
        or start.code_hash != end.code_hash
    ):
        raise ValueError("uncovered or changed NFT account window")
    return end.owner, start.block_time, end.block_time
