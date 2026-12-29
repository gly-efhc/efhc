(
    'Provider-attested NFT ownership windows using existing TON Center '
    'SDK.\n\nTrust boundary matches the existing provider-attested '
    'historical account\npath, not a cryptographic validator consensus '
    'proof. Positive ownership\nonly: missing data never proves '
    'absence or authorizes a speculative tail.\n'
)

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from app.domain.temporal_energy import Interval, WalletPeriod
from app.integrations.ton_sdk_evidence import (
    account_predecessor,
    hash_bytes,
    masterchain_head_seqno,
    toncenter_block_membership,
    toncenter_finality_observation,
)
from app.integrations.ton_sdk_pagination import unsigned_int
from app.integrations.ton_sdk_transport import open_toncenter_reader
from app.integrations.vip_collection_api import (
    SnapshotItem,
    Transfer,
    paced_collection_read,
)
from app.integrations.vip_ownership_evidence import (
    HistoricalNftState,
    historical_nft_state,
    unchanged_owner_candidate,
    verify_finalized_transfer,
)
from app.lib.ton_address import canonicalize_ton_address

MAX_TRANSITIONS = 64
MAX_ITEMS = 64


def _one(page: dict[str, Any], key: str) -> dict[str, Any]:
    rows = page.get(key)
    if (
        not isinstance(rows, list)
        or len(rows) != 1
        or not isinstance(rows[0], dict)
    ):
        raise ValueError("ambiguous NFT evidence response")
    return rows[0]


async def _paced(method, *args, **kwargs):
    # Shared bounded retry policy for collection reads; no user fanout.
    return await paced_collection_read(method, *args, **kwargs)


async def _exact(
    reader,
    digest: bytes,
    *,
    account: str,
    lt: int,
    ceiling: HistoricalNftState,
):
    exact = await _paced(reader.exact_transaction, digest.hex())
    row = _one(exact, "transactions")
    seq = toncenter_finality_observation(exact, digest.hex())
    when = datetime.fromtimestamp(unsigned_int(row.get("now")), UTC)
    if (
        hash_bytes(row.get("hash")) != digest
        or canonicalize_ton_address(row.get("account")) != account
        or unsigned_int(row.get("lt")) != lt
        or when > ceiling.block_time
        or seq > ceiling.masterchain_seqno
    ):
        raise ValueError("NFT historical transaction anchor mismatch")
    blocks = await _paced(
        reader.masterchain_member_block, row["block_ref"], seq
    )
    toncenter_block_membership(
        row,
        exact,
        blocks,
        network="mainnet",
        head_seqno=ceiling.masterchain_seqno,
    )
    return row, exact, blocks


async def qualified_item_periods(
    reader,
    *,
    item: SnapshotItem,
    lower: dict[str, Any],
    upper: dict[str, Any],
    events: tuple[Transfer, ...],
) -> tuple[WalletPeriod, ...]:
    (
        'Verify positive direct ownership over two provider-attested '
        'boundaries.\n\n    Every intervening transaction must be '
        'accounted for by a confirmed NFT\n    transfer. An '
        'unsupported transaction, code change, missing predecessor,\n  '
        '  stale index or owner mismatch rejects the window, not the '
        'NFT owner.\n    '
    )
    a = historical_nft_state(
        await _paced(
            reader.historical_account_state,
            item.nft_address,
            seqno=unsigned_int(lower["seqno"]),
        ),
        lower,
        item=item,
    )
    b = historical_nft_state(
        await _paced(
            reader.historical_account_state,
            item.nft_address,
            seqno=unsigned_int(upper["seqno"]),
        ),
        upper,
        item=item,
    )
    if (
        a.block_time >= b.block_time
        or a.masterchain_seqno >= b.masterchain_seqno
        or a.code_hash != b.code_hash
        or a.tx_lt > b.tx_lt
    ):
        raise ValueError("invalid NFT historical window")
    await _exact(
        reader,
        a.tx_hash,
        account=item.nft_address,
        lt=a.tx_lt,
        ceiling=a,
    )
    if a.tx_lt == b.tx_lt:
        if a.tx_hash != b.tx_hash:
            raise ValueError(
                "same NFT logical time with conflicting hash"
            )
        await _exact(
            reader,
            b.tx_hash,
            account=item.nft_address,
            lt=b.tx_lt,
            ceiling=b,
        )
        owner, left, right = unchanged_owner_candidate(
            replace(item, wallet_address=b.owner, tx_lt=b.tx_lt),
            a,
            b,
        )
        # An indexed transfer in the purported unchanged interval
        # contradicts
        # the historical anchor and cannot be silently omitted.
        if any(a.tx_lt < event.tx_lt <= b.tx_lt for event in events):
            raise ValueError("conflicting NFT transfer history")
        return (WalletPeriod(owner, Interval(left, right)),)

    indexed = {
        event.tx_hash: event
        for event in events
        if a.tx_lt < event.tx_lt <= b.tx_lt
    }
    chain: list[Transfer] = []
    digest, lt = b.tx_hash, b.tx_lt
    previous_time = b.block_time
    while (digest, lt) != (a.tx_hash, a.tx_lt):
        if len(chain) >= MAX_TRANSITIONS or not a.tx_lt < lt <= b.tx_lt:
            raise ValueError("incomplete NFT account chain")
        row, exact, blocks = await _exact(
            reader,
            digest,
            account=item.nft_address,
            lt=lt,
            ceiling=b,
        )
        event = indexed.pop(digest.hex(), None)
        if (
            event is None
            or not a.block_time <= event.effective_at <= previous_time
        ):
            raise ValueError("unaccounted NFT account transaction")
        verify_finalized_transfer(
            event, exact, blocks, head_seqno=b.masterchain_seqno
        )
        chain.append(event)
        previous_time = event.effective_at
        prev_hash, prev_lt = account_predecessor("toncenter", row)
        if prev_hash == bytes(32) or not 0 < prev_lt < lt:
            raise ValueError("invalid NFT account predecessor")
        digest, lt = prev_hash, prev_lt
    if indexed:
        raise ValueError(
            "indexed NFT transfers absent from exact account chain"
        )
    owner, left = a.owner, a.block_time
    periods = []
    for event in reversed(chain):
        if (
            event.old_wallet_address != owner
            or event.effective_at < left
        ):
            raise ValueError("NFT ownership continuity conflict")
        if left < event.effective_at:
            periods.append(
                WalletPeriod(owner, Interval(left, event.effective_at))
            )
        owner, left = event.wallet_address, event.effective_at
    if owner != b.owner:
        raise ValueError("NFT historical ending owner mismatch")
    if left < b.block_time:
        periods.append(
            WalletPeriod(owner, Interval(left, b.block_time))
        )
    return tuple(periods)


async def qualify_collection_window(
    *,
    api_key: str,
    start: datetime,
    cutoff: datetime,
    items: tuple[SnapshotItem, ...],
    events: tuple[Transfer, ...],
) -> tuple[Interval, tuple[WalletPeriod, ...]]:
    (
        'Collection-selected NFT checks, not a claim of universal NFT '
        'coverage.'
    )
    if start >= cutoff or len(items) > MAX_ITEMS:
        raise ValueError("NFT qualification window budget")
    async with open_toncenter_reader(
        network="mainnet", api_key=api_key
    ) as reader:
        head = await _paced(reader.masterchain_head)
        head_seq = masterchain_head_seqno(
            "toncenter", head, network="mainnet"
        )
        lower = _one(
            await _paced(
                reader.historical_masterchain_blocks,
                end_utime=int(start.timestamp()),
            ),
            "blocks",
        )
        upper = _one(
            await _paced(
                reader.historical_masterchain_blocks,
                end_utime=int(cutoff.timestamp()),
            ),
            "blocks",
        )
        lower_seq = masterchain_head_seqno(
            "toncenter", {"last": lower}, network="mainnet"
        )
        upper_seq = masterchain_head_seqno(
            "toncenter", {"last": upper}, network="mainnet"
        )
        left = datetime.fromtimestamp(
            unsigned_int(lower["gen_utime"]), UTC
        )
        right = datetime.fromtimestamp(
            unsigned_int(upper["gen_utime"]), UTC
        )
        if not (
            0 < lower_seq < upper_seq <= head_seq
            and left <= start < right <= cutoff
        ):
            raise ValueError(
                "NFT qualification masterchain boundaries unavailable"
            )
        by_item: dict[str, list[Transfer]] = {}
        for event in events:
            by_item.setdefault(event.nft_address, []).append(event)
        ownership = []
        for item in items:
            periods = await qualified_item_periods(
                reader,
                item=item,
                lower=lower,
                upper=upper,
                events=tuple(by_item.get(item.nft_address, ())),
            )
            for period in periods:
                begin = max(start, period.interval.start)
                end = min(right, period.interval.end)
                if begin < end:
                    ownership.append(
                        WalletPeriod(
                            period.wallet, Interval(begin, end)
                        )
                    )
        return Interval(start, right), tuple(ownership)
