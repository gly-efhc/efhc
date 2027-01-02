"""Read-only historical USDT absence evidence for the TON Center SDK."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any

from app.domain.ton_provider_schedule import (
    ProviderPassBudget,
    ProviderProgress,
)
from app.integrations.ton_account_state import (
    _toncenter_account_boc,
    tonapi_pinned_usdt_wallet,
)
from app.integrations.ton_jetton_body import _Slice
from app.integrations.ton_sdk_evidence import (
    _address,
    _block_id_matches,
    _block_identity,
    _network_block,
    hash_bytes,
)
from app.integrations.ton_sdk_pagination import (
    ProviderScan,
    _rows,
    unsigned_int,
)

_FULL_SHARD_IDS = {
    "8000000000000000",
    "-9223372036854775808",
    "9223372036854775808",
}
_MASTERCHAIN_LOOKAHEAD = 8
_MAX_INTERVAL_BLOCKS = 8
_MAX_SHARD_BLOCKS = 64
_MAX_BLOCK_TRANSACTIONS = 128


class HistoricalZeroEvidenceError(ValueError):
    """Fixed categorical local evidence failure; never upstream text."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class _Block:
    seqno: int
    utime: int
    root_hash: str
    file_hash: str

    @classmethod
    def read(
        cls, row: dict[str, Any], *, network: str, workchain: int
    ) -> _Block:
        _network_block(row, network)
        seqno, utime = (
            _full_shard_seqno(row, workchain),
            unsigned_int(row.get("gen_utime")),
        )
        root, file = (
            hash_bytes(row.get("root_hash")),
            hash_bytes(row.get("file_hash")),
        )
        if not utime or not any(root) or not any(file):
            raise HistoricalZeroEvidenceError(
                "block_invalid",
                "invalid historical block",
            )
        return cls(seqno, utime, root.hex(), file.hex())

    @classmethod
    def read_tonapi(
        cls, row: dict[str, Any], *, network: str, workchain: int
    ) -> _Block:
        return cls.read(
            {**row, "workchain": row.get("workchain_id")},
            network=network,
            workchain=workchain,
        )


def _full_shard_seqno(row: dict[str, Any], workchain: int) -> int:
    if (
        type(row.get("workchain")) is not int
        or row["workchain"] != workchain
        or str(row.get("shard")).lower() not in _FULL_SHARD_IDS
    ):
        raise HistoricalZeroEvidenceError(
            "shard_unsupported",
            "unsupported historical shard",
        )
    seqno = unsigned_int(row.get("seqno"))
    if not seqno:
        raise HistoricalZeroEvidenceError(
            "block_sequence_invalid",
            "invalid historical block sequence",
        )
    return seqno


def _owner_slice(owner: str) -> str:
    workchain, address_hash = owner.split(":")
    # addr_std$10 without anycast, followed by the BoC partial-byte
    # marker.
    address = (
        (0b100 << 264)
        | ((int(workchain) & 255) << 256)
        | int(address_hash, 16)
    )
    cell = ((address << 5) | 16).to_bytes(34, "big")
    return base64.b64encode(
        bytes.fromhex("b5ee9c72010101010024000043") + cell
    ).decode("ascii")


def _wallet_at_snapshot(
    response: dict[str, Any], *, snapshot: _Block
) -> tuple[str, bytes, int]:
    ref, stack = response.get("block_id"), response.get("stack")
    if (
        not isinstance(ref, dict)
        or _full_shard_seqno(ref, -1) != snapshot.seqno
        or hash_bytes(ref.get("root_hash")).hex() != snapshot.root_hash
        or hash_bytes(ref.get("file_hash")).hex() != snapshot.file_hash
        or type(response.get("exit_code")) is not int
        or response["exit_code"] != 0
        or not isinstance(stack, list)
        or len(stack) != 1
    ):
        raise HistoricalZeroEvidenceError(
            "getter_snapshot_conflict",
            "historical Jetton getter snapshot conflict",
        )
    entry = stack[0]
    if (
        not isinstance(entry, list)
        or len(entry) != 2
        or entry[0] != "cell"
        or not isinstance(entry[1], dict)
    ):
        raise HistoricalZeroEvidenceError(
            "getter_address_invalid",
            "invalid Jetton getter address",
        )
    cell = _Slice(_toncenter_account_boc(entry[1].get("bytes")))
    wallet = cell.address()
    if (
        wallet is None
        or not wallet.startswith("0:")
        or cell.bits
        or cell.refs
    ):
        raise HistoricalZeroEvidenceError(
            "wallet_address_unsupported",
            "unsupported historical Jetton wallet address",
        )
    last = response.get("last_transaction_id")
    if not isinstance(last, dict):
        raise HistoricalZeroEvidenceError(
            "master_transaction_missing",
            "missing historical master transaction",
        )
    last_hash, last_lt = (
        hash_bytes(last.get("hash")),
        unsigned_int(last.get("lt")),
    )
    if not any(last_hash) or not 0 < last_lt < 2**64:
        raise HistoricalZeroEvidenceError(
            "master_transaction_invalid",
            "invalid historical master transaction",
        )
    return wallet, last_hash, last_lt


def _prove_block_absence(
    rows: list[dict[str, Any]],
    *,
    block: _Block,
    wallet: str,
    expected_count: int,
    provider: str,
    seen: set[bytes],
) -> None:
    if len(rows) != expected_count:
        raise HistoricalZeroEvidenceError(
            "block_transactions_incomplete",
            "incomplete historical block transactions",
        )
    for row in rows:
        if provider == "tonapi":
            member = _block_id_matches(
                row.get("block"), (0, "8000000000000000", block.seqno)
            )
            timestamp = row.get("utime")
        else:
            ref = row.get("block_ref")
            member = (
                isinstance(ref, dict)
                and _full_shard_seqno(ref, 0) == block.seqno
            )
            timestamp = row.get("now")
        tx = hash_bytes(row.get("hash"))
        if (
            not member
            or not any(tx)
            or tx in seen
            or not 0 < unsigned_int(row.get("lt")) < 2**64
        ):
            raise HistoricalZeroEvidenceError(
                "transaction_identity_conflict",
                "historical block transaction identity conflict",
            )
        if (
            unsigned_int(timestamp) != block.utime
            or _address(row.get("account")) == wallet
        ):
            raise HistoricalZeroEvidenceError(
                "wallet_or_timestamp_conflict",
                "historical block contains the wallet or a conflicting "
                "timestamp",
            )
        seen.add(tx)


async def _zero_window(
    reader,
    admitted,
    *,
    provider: str,
    network: str,
    owner: str,
    master: str,
    wallet: str,
    master_hash: str,
    master_lt: int,
    lower: _Block,
    upper: _Block,
    shard_tip: _Block,
    start: int,
    end: int,
) -> dict[str, Any]:
    blocks: list[dict[str, Any]] = []
    seen: set[bytes] = set()
    seqno, latest_utime = shard_tip.seqno, shard_tip.utime
    for _ in range(_MAX_SHARD_BLOCKS):
        block_id = f"(0,8000000000000000,{seqno})"
        if provider == "tonapi":
            row = await admitted(reader.block, block_id)
            block = _Block.read_tonapi(
                row, network=network, workchain=0
            )
            tx_count = unsigned_int(row.get("tx_quantity"))
        else:
            values = _rows(
                await admitted(reader.historical_shard_block, seqno),
                "blocks",
            )
            if len(values) != 1:
                raise HistoricalZeroEvidenceError(
                    "shard_block_ambiguous",
                    "missing or ambiguous historical shard block",
                )
            row = values[0]
            block = _Block.read(row, network=network, workchain=0)
            tx_count = unsigned_int(row.get("tx_count"))
        if (
            block.seqno != seqno
            or block.utime > latest_utime
            or (not blocks and block != shard_tip)
            or any(
                row.get(flag) is not False
                for flag in (
                    "after_merge",
                    "after_split",
                    "before_split",
                )
            )
        ):
            raise HistoricalZeroEvidenceError(
                "shard_topology_conflict",
                "historical shard block or topology conflict",
            )
        if start <= block.utime <= end:
            if tx_count > _MAX_BLOCK_TRANSACTIONS:
                raise HistoricalZeroEvidenceError(
                    "block_transactions_budget",
                    "historical block transaction budget exceeded",
                )
            if provider == "tonapi":
                page = await admitted(
                    reader.block_transactions, block_id
                )
            else:
                page = await admitted(
                    reader.historical_shard_transactions,
                    seqno,
                    limit=tx_count + 1,
                )
            _prove_block_absence(
                _rows(page, "transactions"),
                block=block,
                wallet=wallet,
                expected_count=tx_count,
                provider=provider,
                seen=seen,
            )
        blocks.append(
            {
                "seqno": seqno,
                "utime": block.utime,
                "root_hash": block.root_hash,
                "file_hash": block.file_hash,
                "transaction_count": tx_count,
            }
        )
        if block.utime < start:
            break
        if provider == "tonapi":
            refs = row.get("prev_refs")
            linked = (
                isinstance(refs, list)
                and len(refs) == 1
                and _block_id_matches(
                    refs[0], (0, "8000000000000000", seqno - 1)
                )
            )
        else:
            refs = _rows(row, "prev_blocks")
            linked = (
                len(refs) == 1
                and _full_shard_seqno(refs[0], 0) == seqno - 1
            )
        if not linked:
            raise HistoricalZeroEvidenceError(
                "shard_predecessor_discontinuous",
                "historical shard predecessor is missing or discontinuous",
            )
        seqno, latest_utime = seqno - 1, block.utime
    else:
        raise HistoricalZeroEvidenceError(
            "window_block_budget",
            "historical shard window exceeds the block budget",
        )
    return {
        "provider": provider,
        "network": network,
        "owner": owner,
        "master": master,
        "account": wallet,
        "window_start": start,
        "window_end": end,
        "masterchain_lower": lower.seqno,
        "masterchain_upper": upper.seqno,
        "lower_root_hash": lower.root_hash,
        "lower_file_hash": lower.file_hash,
        "upper_root_hash": upper.root_hash,
        "upper_file_hash": upper.file_hash,
        "master_transaction_hash": master_hash,
        "master_transaction_lt": master_lt,
        "blocks": blocks,
        "operation_count": 0,
    }


async def toncenter_usdt_zero_window(
    reader: Any,
    *,
    network: str,
    owner: str,
    master: str,
    head_seqno: int,
    progress: ProviderProgress,
    scan: ProviderScan,
    budget: ProviderPassBudget,
) -> dict[str, Any]:
    (
        'Verify the whole shard interval and its complete unfiltered '
        'block transactions.'
    )
    start, end = progress.window_start, progress.window_end
    owner, master = _address(owner), _address(master)
    if (
        progress.before_lt is not None
        or not 0 < start < end
        or not scan.exhausted
        or scan.reason != "end_of_history"
        or scan.next_before_lt is not None
    ):
        raise HistoricalZeroEvidenceError(
            "whole_window_required",
            "USDT proof requires an entire historical window",
        )
    if any(
        _address(row.get("jetton_master")) == master
        for row in scan.records
    ):
        raise HistoricalZeroEvidenceError(
            "owner_transfer_present",
            "USDT owner index contains a transfer in the window",
        )

    async def admitted(call, *args, **kwargs):
        budget.require_admission()
        return await call(*args, **kwargs)

    lower_rows = _rows(
        await admitted(
            reader.historical_masterchain_blocks, end_utime=start - 1
        ),
        "blocks",
    )
    upper_rows = _rows(
        await admitted(
            reader.historical_masterchain_blocks, start_utime=end + 1
        ),
        "blocks",
    )
    if (
        len(lower_rows) != 1
        or not 1 <= len(upper_rows) <= _MASTERCHAIN_LOOKAHEAD
    ):
        raise HistoricalZeroEvidenceError(
            "masterchain_boundaries_incomplete",
            "incomplete historical masterchain boundaries",
        )
    lower = _Block.read(lower_rows[0], network=network, workchain=-1)
    if lower.utime >= start:
        raise HistoricalZeroEvidenceError(
            "lower_boundary_conflict",
            "historical masterchain lower boundary conflict",
        )

    previous = lower
    for row in upper_rows:
        upper = _Block.read(row, network=network, workchain=-1)
        if (
            not previous.seqno < upper.seqno <= head_seqno
            or upper.utime <= end
            or upper.utime < previous.utime
        ):
            raise HistoricalZeroEvidenceError(
                "upper_boundary_conflict",
                "historical masterchain upper boundary conflict",
            )
        previous = upper
        page = await admitted(
            reader.historical_shard_interval,
            upper.seqno,
            limit=_MAX_INTERVAL_BLOCKS + 1,
        )
        state = _rows(page, "blocks")
        if len(state) > _MAX_INTERVAL_BLOCKS:
            raise HistoricalZeroEvidenceError(
                "masterchain_interval_budget",
                "historical masterchain interval exceeds block budget",
            )
        interval = {}
        for candidate in state:
            ref = candidate.get("masterchain_block_ref")
            block = _Block.read(candidate, network=network, workchain=0)
            if (
                not isinstance(ref, dict)
                or _full_shard_seqno(ref, -1) != upper.seqno
                or block.seqno in interval
                or block.utime > upper.utime
            ):
                raise HistoricalZeroEvidenceError(
                    "shard_interval_conflict",
                    "historical shard interval conflicts with its masterchain "
                    "block",
                )
            interval[block.seqno] = block
        if interval:
            shard_tip = interval[max(interval)]
            if shard_tip.utime > end:
                break
    else:
        raise HistoricalZeroEvidenceError(
            "shard_snapshot_missing",
            "missing shard snapshot after the historical window",
        )

    argument = _owner_slice(owner)
    before = await admitted(
        reader.historical_jetton_wallet,
        master,
        argument,
        seqno=lower.seqno,
    )
    after = await admitted(
        reader.historical_jetton_wallet,
        master,
        argument,
        seqno=upper.seqno,
    )
    binding = _wallet_at_snapshot(after, snapshot=upper)
    if _wallet_at_snapshot(before, snapshot=lower) != binding:
        raise HistoricalZeroEvidenceError(
            "master_wallet_changed",
            "historical Jetton master or wallet changed across the window",
        )
    wallet, master_transaction, master_lt = binding
    if wallet in (owner, master):
        raise HistoricalZeroEvidenceError(
            "wallet_ambiguous",
            "ambiguous historical Jetton wallet",
        )

    return await _zero_window(
        reader,
        admitted,
        provider="toncenter",
        network=network,
        owner=owner,
        master=master,
        wallet=wallet,
        master_hash=master_transaction.hex(),
        master_lt=master_lt,
        lower=lower,
        upper=upper,
        shard_tip=shard_tip,
        start=start,
        end=end,
    )


def _tonapi_masterchain_candidates(
    page: dict, *, min_utime: int, max_utime: int, head_seqno: int
) -> list[tuple[int, int]]:
    blocks = _rows(page, "blocks")
    if len(blocks) > 96:
        raise HistoricalZeroEvidenceError(
            "historical_lookup_budget",
            "TonAPI historical block lookup exceeds budget",
        )
    candidates = []
    for block in blocks:
        if block.get("workchain_id") != -1:
            continue
        _, shard, seqno = _block_identity(block, provider="tonapi")
        timestamp = unsigned_int(block.get("utime"))
        if shard != "8000000000000000" or not 0 < seqno <= head_seqno:
            raise HistoricalZeroEvidenceError(
                "masterchain_candidate_invalid",
                "invalid TonAPI historical masterchain candidate",
            )
        if min_utime <= timestamp <= max_utime:
            candidates.append((seqno, timestamp))
    candidates.sort()
    if any(
        s >= t or u > v
        for (s, u), (t, v) in zip(
            candidates, candidates[1:], strict=False
        )
    ):
        raise HistoricalZeroEvidenceError(
            "historical_block_order_conflict",
            "conflicting TonAPI historical block order",
        )
    return candidates


def _verify_tonapi_snapshot(response: dict, snapshot: _Block) -> None:
    ref = response.get("id")
    if (
        not isinstance(ref, dict)
        or _full_shard_seqno(ref, -1) != snapshot.seqno
        or hash_bytes(ref.get("root_hash")).hex() != snapshot.root_hash
        or hash_bytes(ref.get("file_hash")).hex() != snapshot.file_hash
    ):
        raise HistoricalZeroEvidenceError(
            "masterchain_snapshot_conflict",
            "TonAPI historical masterchain snapshot conflict",
        )


async def tonapi_usdt_zero_window(
    reader: Any,
    *,
    network: str,
    owner: str,
    master: str,
    head_seqno: int,
    progress: ProviderProgress,
    scan: ProviderScan,
    budget: ProviderPassBudget,
) -> dict[str, Any]:
    (
        "Qualify absence against TonAPI's own pinned minter state and "
        'block listings.'
    )
    start, end = progress.window_start, progress.window_end
    owner, master = _address(owner), _address(master)
    if (
        progress.before_lt is not None
        or not 0 < start < end
        or not scan.exhausted
        or scan.reason != "end_of_history"
        or scan.next_before_lt is not None
    ):
        raise HistoricalZeroEvidenceError(
            "whole_window_required",
            "USDT proof requires an entire historical window",
        )
    if any(
        _address(row["jetton"]["address"]) == master
        for row in scan.records
    ):
        raise HistoricalZeroEvidenceError(
            "owner_transfer_present",
            "USDT owner index contains a transfer in the window",
        )

    async def admitted(call, *args, **kwargs):
        budget.require_admission()
        return await call(*args, **kwargs)

    async def snapshot(seqno: int, timestamp: int) -> _Block:
        row = await admitted(
            reader.block, f"(-1,8000000000000000,{seqno})"
        )
        parsed = _Block.read_tonapi(row, network=network, workchain=-1)
        if parsed.seqno != seqno or parsed.utime != timestamp:
            raise HistoricalZeroEvidenceError(
                "masterchain_lookup_conflict",
                "TonAPI historical masterchain lookup conflict",
            )
        return parsed

    low, high = (
        max(1, start - _MASTERCHAIN_LOOKAHEAD),
        end + _MASTERCHAIN_LOOKAHEAD,
    )
    before = await admitted(
        reader.historical_blocks, start_utime=low, end_utime=start - 1
    )
    after = await admitted(
        reader.historical_blocks, start_utime=end + 1, end_utime=high
    )
    lowers = _tonapi_masterchain_candidates(
        before,
        min_utime=low,
        max_utime=start - 1,
        head_seqno=head_seqno,
    )
    uppers = _tonapi_masterchain_candidates(
        after, min_utime=end + 1, max_utime=high, head_seqno=head_seqno
    )
    if not lowers or not uppers:
        raise HistoricalZeroEvidenceError(
            "masterchain_boundaries_missing",
            "missing TonAPI historical masterchain boundaries",
        )
    lower = await snapshot(*lowers[-1])
    for seqno, timestamp in uppers[:_MASTERCHAIN_LOOKAHEAD]:
        if seqno <= lower.seqno:
            raise HistoricalZeroEvidenceError(
                "masterchain_sequence_conflict",
                "TonAPI historical masterchain sequence conflict",
            )
        upper = await snapshot(seqno, timestamp)
        page = await admitted(reader.masterchain_blocks, seqno)
        state = _rows(page, "blocks")
        if len(state) > _MAX_INTERVAL_BLOCKS:
            raise HistoricalZeroEvidenceError(
                "masterchain_interval_budget",
                "TonAPI masterchain interval exceeds block budget",
            )
        interval = {}
        for row in state:
            if row.get("workchain_id") != 0:
                continue
            block = _Block.read_tonapi(
                row, network=network, workchain=0
            )
            if block.seqno in interval or block.utime > upper.utime:
                raise HistoricalZeroEvidenceError(
                    "shard_interval_conflict",
                    "conflicting TonAPI historical shard interval",
                )
            interval[block.seqno] = block
        if interval:
            shard_tip = interval[max(interval)]
            if shard_tip.utime > end:
                break
    else:
        raise HistoricalZeroEvidenceError(
            "shard_snapshot_missing",
            "missing TonAPI shard block after the historical window",
        )

    witnesses = []
    for block in (lower, upper):
        target = (
            '(-1,8000000000000000,'
            f"""{block.seqno}"""
            ','
            f"""{block.root_hash}"""
            ','
            f"""{block.file_hash}"""
            ')'
        )
        response = await admitted(
            reader.raw_account_state, master, target_block=target
        )
        _verify_tonapi_snapshot(response, block)
        witnesses.append(
            tonapi_pinned_usdt_wallet(
                response,
                master=master,
                owner=owner,
                network=network,
                snapshot_utime=block.utime,
            )
        )
    if witnesses[0] != witnesses[1]:
        raise HistoricalZeroEvidenceError(
            "master_wallet_changed",
            "TonAPI historical minter or wallet changed across the window",
        )
    wallet, master_hash, master_lt = witnesses[0]
    if wallet in (owner, master):
        raise HistoricalZeroEvidenceError(
            "wallet_ambiguous",
            "ambiguous historical Jetton wallet",
        )

    return await _zero_window(
        reader,
        admitted,
        provider="tonapi",
        network=network,
        owner=owner,
        master=master,
        wallet=wallet,
        master_hash=master_hash,
        master_lt=master_lt,
        lower=lower,
        upper=upper,
        shard_tip=shard_tip,
        start=start,
        end=end,
    )
