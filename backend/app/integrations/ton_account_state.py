"""Read the explicit ShardAccount predecessor from TonAPI's pinned state response."""
from __future__ import annotations

from app.integrations.ton_jetton_body import _Cell, _Slice, _read_boc
from app.integrations.ton_sdk_evidence import hash_bytes
from app.integrations.ton_sdk_pagination import unsigned_int
from app.lib.ton_address import canonicalize_ton_address

_MAX_PROOF_BYTES = 256 * 1024
_MAX_PROOF_CELLS = 2048


def _ordinary(cells: list[_Cell], index: int) -> _Slice:
    if cells[index].exotic:
        raise ValueError("pinned state path is pruned or exotic")
    return _Slice(cells, index)


def _merkle_view(cells: list[_Cell], root: int, expected_hash: bytes) -> _Slice:
    cell = cells[root]
    view = _Slice(cells, root)
    if (not cell.exotic or len(cell.bits) != 280 or len(cell.refs) != 1
            or view.uint(8) != 3 or view.uint(256).to_bytes(32, "big") != expected_hash):
        raise ValueError("TonAPI declared proof root mismatch")
    return _ordinary(cells, cell.refs[0])


def _state_boc(raw: object, *, root_count: int = 1, proof: bool = False):
    if (not isinstance(raw, str) or not 0 < len(raw) <= 2 * _MAX_PROOF_BYTES
            or len(raw) % 2 or any(c not in "0123456789abcdefABCDEF" for c in raw)):
        raise ValueError("invalid TonAPI state proof encoding")
    return _read_boc(
        bytes.fromhex(raw), max_bytes=_MAX_PROOF_BYTES, max_cells=_MAX_PROOF_CELLS,
        root_count=root_count, allow_proof_cells=proof,
    )


def _represented_state(raw: object, block: dict, *, global_id: int,
                       account_hash: int | None = None) -> _Slice:
    cells, (block_root, state_root) = _state_boc(raw, root_count=2, proof=True)
    header = _merkle_view(cells, block_root, hash_bytes(block.get("root_hash")))
    if (header.uint(32) != 0x11EF55AA or header.uint(32) != global_id
            or header.bits or len(header.refs) != 4):
        raise ValueError("invalid represented TON block")
    update = cells[header.refs[2]]
    update_view = _Slice(cells, header.refs[2])
    if (not update.exotic or len(update.bits) != 552 or len(update.refs) != 2
            or update_view.uint(8) != 4):
        raise ValueError("missing TON state update declaration")
    update_view.uint(256)
    state = _merkle_view(cells, state_root, update_view.uint(256).to_bytes(32, "big"))
    if state.uint(32) != 0x9023AFE2 or state.uint(32) != global_id or state.uint(2) != 0:
        raise ValueError("invalid represented shard state")
    prefix_bits, workchain, prefix = state.uint(6), state.uint(32), state.uint(64)
    if prefix_bits > 60:
        raise ValueError("invalid shard prefix length")
    prefix_mask = ((1 << prefix_bits) - 1) << (64 - prefix_bits)
    if prefix & ~prefix_mask or (account_hash is not None and account_hash >> 192 & prefix_mask != prefix):
        raise ValueError("account outside represented shard")
    shard = f"{prefix | (1 << (63 - prefix_bits)):016x}"
    if (type(block.get("workchain")) is not int or workchain != block["workchain"] & 0xFFFFFFFF
            or str(block.get("shard")).lower() != shard
            or state.uint(32) != unsigned_int(block.get("seqno"))):
        raise ValueError("TonAPI represented shard conflicts with the pinned block")
    return state


def _label(edge: _Slice, remaining: int) -> str:
    if edge.uint(1) == 0:
        length = 0
        while edge.uint(1):
            length += 1
            if length > remaining:
                raise ValueError("invalid short dictionary label")
    else:
        same = edge.uint(1)
        repeated = edge.uint(1) if same else 0
        length = edge.uint(remaining.bit_length())
        if length > remaining:
            raise ValueError("invalid dictionary label length")
        if same:
            return str(repeated) * length
    return f"{edge.uint(length):0{length}b}" if length else ""


def _account_leaf(accounts: _Slice, key: str) -> _Slice | None:
    if accounts.uint(1) == 0:
        return None
    if not accounts.refs:
        raise ValueError("missing account dictionary root")
    edge_index = accounts.refs[0]
    while True:
        edge = _ordinary(accounts.cells, edge_index)
        label = _label(edge, len(key))
        if not key.startswith(label):
            return None
        key = key[len(label):]
        if not key:
            return edge
        if len(edge.refs) < 2:
            raise ValueError("invalid account dictionary fork")
        edge_index = edge.refs[int(key[0])]
        key = key[1:]


def tonapi_pinned_last_transaction(response: dict, *, account: str, network: str,
                                   snapshot_utime: int) -> tuple[str, int] | None:
    """Extract last transaction from the addressed leaf in the provider's pinned proof.

    Check the declared block/state references and open dictionary path. This
    is provider evidence, without cryptographic authentication of proof cells.
    The caller establishes exact transaction membership in the window path.
    An open path that excludes the account is absence, not a zero-LT anchor.
    """
    if network not in ("mainnet", "testnet"):
        raise ValueError("unsupported TON network")
    global_id = {"mainnet": -239, "testnet": -3}[network] & 0xFFFFFFFF
    account = canonicalize_ton_address(account)
    workchain, address_hash = account.split(":")
    key = int(address_hash, 16)
    master_block, shard = response.get("id"), response.get("shardblk")
    if (not isinstance(master_block, dict) or master_block.get("workchain") != -1
            or not isinstance(shard, dict) or shard.get("workchain") != int(workchain)):
        raise ValueError("invalid pinned account block metadata")
    master = _represented_state(response.get("shard_proof"), master_block, global_id=global_id)
    shard_state = _represented_state(response.get("proof"), shard, global_id=global_id,
                                     account_hash=key)
    master.uint(32)  # vertical sequence number
    shard_state.uint(32)
    if (master.uint(32) != snapshot_utime or not 0 < shard_state.uint(32) <= snapshot_utime
            or len(shard_state.refs) < 3):
        raise ValueError("invalid pinned account snapshot scope")
    leaf = _account_leaf(_ordinary(shard_state.cells, shard_state.refs[1]), f"{key:0256b}")
    if leaf is None:
        if response.get("state") != "":
            raise ValueError("TonAPI state conflicts with absent account path")
        return None
    state_cells, (root,) = _state_boc(response.get("state"))
    live_state = _ordinary(state_cells, root)
    if live_state.uint(1) != 1 or live_state.address() != account:
        raise ValueError("TonAPI account state address mismatch")
    leaf.uint(5)  # DepthBalanceInfo split_depth
    leaf.coins()
    if leaf.uint(1):  # ExtraCurrencyCollection dictionary
        if not leaf.refs:
            raise ValueError("missing account balance dictionary")
        leaf.refs.pop(0)
    last_hash, last_lt = leaf.uint(256), leaf.uint(64)
    if leaf.bits or len(leaf.refs) != 1 or not last_hash or not last_lt:
        raise ValueError("invalid pinned ShardAccount last transaction")
    return f"{last_hash:064x}", last_lt
