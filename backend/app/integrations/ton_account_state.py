(
    "Read the explicit ShardAccount predecessor from TonAPI's pinned "
    'state response.'
)

from __future__ import annotations

import base64
from dataclasses import dataclass

from app.integrations.ton_jetton_body import (
    _Cell,
    _ordinary_commitment,
    _ordinary_commitments,
    _read_boc,
    _Slice,
)
from app.integrations.ton_sdk_evidence import hash_bytes
from app.integrations.ton_sdk_pagination import unsigned_int
from app.lib.ton_address import canonicalize_ton_address

_MAX_PROOF_BYTES = 256 * 1024
_MAX_PROOF_CELLS = 2048
_USDT_MINTER_CODE = bytes.fromhex(
    "18d5b6e780ff0bb451254c2c760d09d6e485638cd1407abb97078752c3c1c9ee"
)
# Official Mainnet USDT master and library reference. TON Core docs
# 83a5d575511e62424a7b21b5c6270492fc5255bd:
# content/contracts/techniques/using-on-chain-libraries.mdx (USDT snippet).
# Stablecoin storage/StateInit: 5a3b500267b0bdfc6505a08e5ac661c805cab8b0,
# contracts/jetton-wallet.fc and contracts/jetton-utils.fc.
_USDT_MASTER = (
    "0:b113a994b5024a16719f69139328eb759596c38a25f59028b146fecdc3621dfe"
)
_USDT_WALLET_LIBRARY = bytes.fromhex(
    "8f452d7a4dfd74066b682365177259ed05734435be76b5fd4bd5d8af2b7c3d68"
)


def _is_pinned_usdt_library(cell: _Cell) -> bool:
    return (
        cell.exotic
        and not cell.refs
        and cell.level_mask == 0
        and len(cell.bits) == 264
        and int(cell.bits, 2).to_bytes(33, "big")
        == b"\x02" + _USDT_WALLET_LIBRARY
    )


def _ordinary(cells: list[_Cell], index: int) -> _Slice:
    if cells[index].exotic:
        raise ValueError("pinned state path is pruned or exotic")
    return _Slice(cells, index)


def _merkle_view(
    cells: list[_Cell], root: int, expected_hash: bytes
) -> _Slice:
    cell = cells[root]
    view = _Slice(cells, root)
    if (
        not cell.exotic
        or len(cell.bits) != 280
        or len(cell.refs) != 1
        or view.uint(8) != 3
        or view.uint(256).to_bytes(32, "big") != expected_hash
    ):
        raise ValueError("TonAPI declared proof root mismatch")
    return _ordinary(cells, cell.refs[0])


def _state_boc(
    raw: object, *, root_count: int = 1, proof: bool = False
):
    if (
        not isinstance(raw, str)
        or not 0 < len(raw) <= 2 * _MAX_PROOF_BYTES
        or len(raw) % 2
        or any(c not in "0123456789abcdefABCDEF" for c in raw)
    ):
        raise ValueError("invalid TonAPI state proof encoding")
    return _read_boc(
        bytes.fromhex(raw),
        max_bytes=_MAX_PROOF_BYTES,
        max_cells=_MAX_PROOF_CELLS,
        root_count=root_count,
        allow_proof_cells=proof,
    )


def _represented_state(
    raw: object,
    block: dict,
    *,
    global_id: int,
    account_hash: int | None = None,
) -> _Slice:
    cells, (block_root, state_root) = _state_boc(
        raw, root_count=2, proof=True
    )
    header = _merkle_view(
        cells, block_root, hash_bytes(block.get("root_hash"))
    )
    if (
        header.uint(32) != 0x11EF55AA
        or header.uint(32) != global_id
        or header.bits
        or len(header.refs) != 4
    ):
        raise ValueError("invalid represented TON block")
    update = cells[header.refs[2]]
    update_view = _Slice(cells, header.refs[2])
    if (
        not update.exotic
        or len(update.bits) != 552
        or len(update.refs) != 2
        or update_view.uint(8) != 4
    ):
        raise ValueError("missing TON state update declaration")
    update_view.uint(256)
    state = _merkle_view(
        cells, state_root, update_view.uint(256).to_bytes(32, "big")
    )
    if (
        state.uint(32) != 0x9023AFE2
        or state.uint(32) != global_id
        or state.uint(2) != 0
    ):
        raise ValueError("invalid represented shard state")
    prefix_bits, workchain, prefix = (
        state.uint(6),
        state.uint(32),
        state.uint(64),
    )
    if prefix_bits > 60:
        raise ValueError("invalid shard prefix length")
    prefix_mask = ((1 << prefix_bits) - 1) << (64 - prefix_bits)
    if prefix & ~prefix_mask or (
        account_hash is not None
        and account_hash >> 192 & prefix_mask != prefix
    ):
        raise ValueError("account outside represented shard")
    shard = f"{prefix | (1 << (63 - prefix_bits)):016x}"
    if (
        type(block.get("workchain")) is not int
        or workchain != block["workchain"] & 0xFFFFFFFF
        or str(block.get("shard")).lower() != shard
        or state.uint(32) != unsigned_int(block.get("seqno"))
    ):
        raise ValueError(
            "TonAPI represented shard conflicts with the pinned block"
        )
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
        key = key[len(label) :]
        if not key:
            return edge
        if len(edge.refs) < 2:
            raise ValueError("invalid account dictionary fork")
        edge_index = edge.refs[int(key[0])]
        key = key[1:]


@dataclass(frozen=True)
class _PinnedAccount:
    last: tuple[str, int]
    state: _Slice
    leaf: _Slice


def _tonapi_pinned_account(
    response: dict,
    *,
    account: str,
    network: str,
    snapshot_utime: int,
    allow_library_cells: bool = False,
) -> _PinnedAccount | None:
    if network not in ("mainnet", "testnet"):
        raise ValueError("unsupported TON network")
    global_id = {"mainnet": -239, "testnet": -3}[network] & 0xFFFFFFFF
    account = canonicalize_ton_address(account)
    workchain, address_hash = account.split(":")
    key = int(address_hash, 16)
    master_block, shard = response.get("id"), response.get("shardblk")
    if (
        not isinstance(master_block, dict)
        or master_block.get("workchain") != -1
        or not isinstance(shard, dict)
        or shard.get("workchain") != int(workchain)
    ):
        raise ValueError("invalid pinned account block metadata")
    master = _represented_state(
        response.get("shard_proof"), master_block, global_id=global_id
    )
    shard_state = _represented_state(
        response.get("proof"),
        shard,
        global_id=global_id,
        account_hash=key,
    )
    master.uint(32)  # vertical sequence number
    shard_state.uint(32)
    if (
        master.uint(32) != snapshot_utime
        or not 0 < shard_state.uint(32) <= snapshot_utime
        or len(shard_state.refs) < 3
    ):
        raise ValueError("invalid pinned account snapshot scope")
    leaf = _account_leaf(
        _ordinary(shard_state.cells, shard_state.refs[1]),
        f"{key:0256b}",
    )
    if leaf is None:
        if response.get("state") != "":
            raise ValueError(
                "TonAPI state conflicts with absent account path"
            )
        return None
    state_cells, (root,) = _state_boc(
        response.get("state"), proof=allow_library_cells
    )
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
    return _PinnedAccount(
        (f"{last_hash:064x}", last_lt), live_state, leaf
    )


def tonapi_pinned_last_transaction(
    response: dict, *, account: str, network: str, snapshot_utime: int
) -> tuple[str, int] | None:
    (
        'Extract last hash/LT from the addressed leaf in an attested '
        'pinned state.\n\n    The caller establishes exact transaction '
        'membership in the window path.\n    An open path that '
        'excludes the account is absence, not a zero-LT anchor.\n    '
    )
    pinned = _tonapi_pinned_account(
        response,
        account=account,
        network=network,
        snapshot_utime=snapshot_utime,
    )
    return pinned.last if pinned is not None else None


def _account_commitment(
    pinned: _PinnedAccount, *, allow_library_cells: bool = False
) -> tuple[bytes, int]:
    index = pinned.leaf.refs[0]
    cell = pinned.leaf.cells[index]
    if not cell.exotic:
        return _ordinary_commitments(
            pinned.leaf.cells,
            root=index,
            allow_library_cells=allow_library_cells,
        )[index]
    part = _Slice(pinned.leaf.cells, index)
    if cell.refs or part.uint(8) != 1:
        raise ValueError("invalid pruned Account reference")
    mask = part.uint(8)
    count = mask.bit_count()
    if (
        not 0 < mask <= 7
        or cell.level_mask != mask
        or len(part.bits) != count * 272
    ):
        raise ValueError("invalid pruned Account reference")
    digest = part.uint(256).to_bytes(32, "big")
    part.uint(256 * (count - 1))
    return digest, part.uint(16)


def _active_code_and_data(state: _Slice) -> tuple[int, int]:
    for _ in range(2):
        size = state.uint(3)  # StorageUsed VarUInteger 7
        if size == 7:
            raise ValueError("invalid historical account storage size")
        state.uint(size * 8)
    storage_info = state.uint(3)
    if storage_info == 1:
        state.uint(256)
    elif storage_info != 0:
        raise ValueError("unsupported historical account storage info")
    state.uint(32)  # last_paid
    if state.uint(1):
        state.coins()  # due_payment
    state.uint(
        64
    )  # AccountStorage LT is distinct from the ShardAccount LT
    state.coins()
    if state.uint(1):
        if not state.refs:
            raise ValueError("missing extra currency dictionary")
        state.refs.pop(0)
    # account_active plus StateInit without split depth, tick-tock or
    # libraries.
    if state.uint(6) != 0b100110 or state.bits or len(state.refs) != 2:
        raise ValueError("unsupported historical wallet state init")
    return state.refs[0], state.refs[1]


def _toncenter_account_boc(
    value: object, *, allow_library_cells: bool = False
) -> list[_Cell]:
    if not isinstance(value, str) or not 0 < len(value) <= 4 * (
        (_MAX_PROOF_BYTES + 2) // 3
    ):
        raise ValueError("missing historical TON Center wallet BoC")
    raw = base64.b64decode(value, validate=True)
    if base64.b64encode(raw).decode("ascii") != value:
        raise ValueError("invalid TON Center wallet BoC encoding")
    cells, _ = _read_boc(
        raw, max_bytes=_MAX_PROOF_BYTES, max_cells=_MAX_PROOF_CELLS,
        allow_proof_cells=allow_library_cells,
    )
    return cells


def historical_jetton_wallet_binding(
    provider: str,
    response: dict,
    *,
    account: str,
    owner: str,
    master: str,
    network: str,
    snapshot_utime: int,
) -> dict[str, str] | None:
    (
        "Check the reference or pinned USDT Jetton wallet layout in a "
        'pinned account state.\n\n    Require matching stored '
        'addresses, installed/embedded code, and the account\n    '
        "address derived from that wallet's canonical zero-balance "
        'StateInit. Other\n    layouts and unavailable state cannot '
        'qualify a historical wallet.\n    '
    )
    account, owner, master = map(
        canonicalize_ton_address, (account, owner, master)
    )
    stablecoin = network == "mainnet" and master == _USDT_MASTER
    if provider == "tonapi":
        pinned = _tonapi_pinned_account(
            response,
            account=account,
            network=network,
            snapshot_utime=snapshot_utime,
            allow_library_cells=stablecoin,
        )
        if pinned is None:
            return None
        cells = pinned.state.cells
        commitments = _ordinary_commitments(
            cells, allow_library_cells=stablecoin
        )
        if commitments[0] != _account_commitment(
            pinned, allow_library_cells=stablecoin
        ):
            raise ValueError(
                
                    'historical wallet state conflicts with pinned '
                    'account leaf'
                
            )
        code_index, data_index = _active_code_and_data(pinned.state)
        code = commitments[code_index]
        code_cell = cells[code_index]
        data = _ordinary(cells, data_index)
    elif provider == "toncenter":
        if response.get("state") != "active":
            return None
        code_cells = _toncenter_account_boc(
            response.get("code"), allow_library_cells=stablecoin
        )
        code = _ordinary_commitments(
            code_cells, allow_library_cells=stablecoin
        )[0]
        code_cell = code_cells[0]
        cells = _toncenter_account_boc(response.get("data"))
        commitments = _ordinary_commitments(cells)
        data = _ordinary(cells, 0)
    else:
        raise ValueError("unsupported TON provider")
    # The official stablecoin uses status:uint4 before balance and no
    # embedded wallet code reference. Its code is a pinned library cell.
    # Never use this branch for a different master or fall back on mismatch.
    if stablecoin:
        if not _is_pinned_usdt_library(code_cell):
            raise ValueError("historical USDT wallet library mismatch")
        data.uint(4)
    data.coins()
    addresses = data.bits
    if (
        data.address() != owner
        or data.address() != master
        or data.bits
        or len(data.refs) != (0 if stablecoin else 1)
    ):
        raise ValueError(
            "historical Jetton wallet owner/master mismatch"
        )
    if stablecoin:
        initial_data = _ordinary_commitment("00000000" + addresses, ())
    else:
        if commitments[data.refs[0]] != code:
            raise ValueError("historical Jetton wallet code mismatch")
        initial_data = _ordinary_commitment("0000" + addresses, (code,))
    address_hash, _ = _ordinary_commitment(
        "00110", (code, initial_data)
    )
    if account != f"{master.split(':')[0]}:{address_hash.hex()}":
        raise ValueError(
            "historical Jetton wallet StateInit address mismatch"
        )
    return {
        "account": account,
        "owner": owner,
        "master": master,
        "code_hash": code[0].hex(),
    }


def tonapi_pinned_usdt_last_transaction(
    response: dict,
    *,
    account: str,
    owner: str,
    master: str,
    network: str,
    snapshot_utime: int,
) -> tuple[str, int] | None:
    """Use the library-aware anchor only after exact USDT binding proof."""
    if (
        network != "mainnet"
        or canonicalize_ton_address(master) != _USDT_MASTER
    ):
        raise ValueError("unsupported historical USDT master")
    binding = historical_jetton_wallet_binding(
        "tonapi", response, account=account, owner=owner, master=master,
        network=network, snapshot_utime=snapshot_utime,
    )
    if binding is None:
        return None
    pinned = _tonapi_pinned_account(
        response,
        account=account,
        network=network,
        snapshot_utime=snapshot_utime,
        allow_library_cells=True,
    )
    return pinned.last if pinned is not None else None


def tonapi_pinned_usdt_wallet(
    response: dict,
    *,
    master: str,
    owner: str,
    network: str,
    snapshot_utime: int,
) -> tuple[str, str, int]:
    (
        'Derive the address only from the supported stablecoin '
        "minter's pinned state."
    )

    def address_bits(raw: str) -> str:
        wc, address_hash = raw.split(":")
        return f"100{int(wc) & 255:08b}{int(address_hash, 16):0256b}"

    master, owner = (
        canonicalize_ton_address(master),
        canonicalize_ton_address(owner),
    )
    if not master.startswith("0:"):
        raise ValueError("unsupported USDT minter workchain")
    pinned = _tonapi_pinned_account(
        response,
        account=master,
        network=network,
        snapshot_utime=snapshot_utime,
        allow_library_cells=True,
    )
    if pinned is None:
        raise ValueError("USDT minter does not exist at the snapshot")
    cells = pinned.state.cells
    commitments = _ordinary_commitments(cells, allow_library_cells=True)
    if commitments[0] != _account_commitment(
        pinned, allow_library_cells=True
    ):
        raise ValueError(
            "historical minter state conflicts with the account leaf"
        )
    code, data = _active_code_and_data(pinned.state)
    if commitments[code][0] != _USDT_MINTER_CODE:
        raise ValueError("unsupported historical USDT minter code")
    part = _ordinary(cells, data)
    part.coins()
    part.address(optional=True)  # admin
    part.address(optional=True)  # next admin
    if (
        part.bits
        or len(part.refs) != 2
        or not cells[part.refs[0]].exotic
    ):
        raise ValueError("invalid stablecoin minter storage")
    initial_data = _ordinary_commitment(
        "00000000" + address_bits(owner) + address_bits(master), ()
    )
    state_hash, _ = _ordinary_commitment(
        "00110", (commitments[part.refs[0]], initial_data)
    )
    return f"0:{state_hash.hex()}", *pinned.last
