"""Pinned Mainnet USDT contract format; synthetic holder, no network calls."""
import base64
from hashlib import sha256

import pytest

from app.integrations.ton_account_state import (
    historical_jetton_wallet_binding,
    tonapi_pinned_last_transaction,
    tonapi_pinned_usdt_last_transaction,
)

OWNER = "0:" + "ab" * 32
MASTER = (
    "0:b113a994b5024a16719f69139328eb759596c38a25f59028b146fecdc3621dfe"
)
# TON Core docs 83a5d575511e62424a7b21b5c6270492fc5255bd:
# content/contracts/techniques/using-on-chain-libraries.mdx.
LIBRARY = "8f452d7a4dfd74066b682365177259ed05734435be76b5fd4bd5d8af2b7c3d68"
CODE_COMMITMENT = (
    "89468f02c78e570802e39979c8516fc38df07ea76a48357e0536f2ba7b3ee37b"
)
LAST_HASH = "33" * 32


def _bits(value, width):
    return f"{value & ((1 << width) - 1):0{width}b}"


def _address(raw):
    return "100" + "0" * 8 + _bits(int(raw[2:], 16), 256)


def _cell_payload(data):
    length = len(data)
    if length % 8:
        data += "1" + "0" * (7 - length % 8)
    payload = int(data or "0", 2).to_bytes(len(data) // 8, "big")
    return length // 8 + (length + 7) // 8, payload


def _synthetic_holder_wallet():
    # Independent representation-hash fixture; no private Bank address.
    lib = sha256(bytes.fromhex("084202" + LIBRARY)).digest()
    assert lib.hex() == CODE_COMMITMENT
    d2, data = _cell_payload("0" * 8 + _address(OWNER) + _address(MASTER))
    data_hash = sha256(bytes((0, d2)) + data).digest()
    d2, init = _cell_payload("00110")
    root = sha256(bytes((2, d2)) + init + b"\0" * 4 + lib + data_hash)
    return "0:" + root.hexdigest()


def _boc(cells, roots=(0,)):
    payload = bytearray()
    for data, refs, exotic in cells:
        d2, raw = _cell_payload(data)
        payload.extend((len(refs) + (8 if exotic else 0), d2))
        payload.extend(raw)
        payload.extend(refs)
    header = bytes.fromhex("b5ee9c72") + bytes(
        (1, 2, len(cells), len(roots), 0)
    )
    return (
        header + len(payload).to_bytes(2, "big")
        + bytes(roots) + payload
    )


def _wallet_data(
    *, owner=OWNER, master=MASTER, status=3, balance=17, tail=""
):
    return (
        _bits(status, 4) + "0001" + _bits(balance, 8)
        + _address(owner) + _address(master) + tail
    )


def _library_bits(library=LIBRARY):
    return "00000010" + _bits(int(library, 16), 256)


def _scope():
    return dict(
        account=_synthetic_holder_wallet(), owner=OWNER, master=MASTER,
        network="mainnet", snapshot_utime=220,
    )


def _center_state(*, owner=OWNER, master=MASTER, library=LIBRARY,
                  status=3, balance=17, tail="", embedded=False,
                  exotic=True):
    code = _boc([(_library_bits(library), [], exotic)])
    data = [(
        _wallet_data(
            owner=owner, master=master, status=status, balance=balance,
            tail=tail,
        ),
        [1] if embedded else [], False,
    )]
    if embedded:
        data.append(("", [], False))
    return {
        "state": "active",
        "code": base64.b64encode(code).decode("ascii"),
        "data": base64.b64encode(_boc(data)).decode("ascii"),
    }


@pytest.mark.parametrize("status,balance", [(0, 17), (3, 128), (15, 1)])
def test_toncenter_pinned_stablecoin_wallet_state(status, balance):
    evidence = historical_jetton_wallet_binding(
        "toncenter", _center_state(status=status, balance=balance), **_scope()
    )
    assert evidence == {
        "account": _synthetic_holder_wallet(),
        "owner": OWNER, "master": MASTER, "code_hash": CODE_COMMITMENT,
    }


@pytest.mark.parametrize("kwargs,error", [
    ({"owner": "0:" + "cc" * 32}, "owner/master mismatch"),
    ({"master": "0:" + "dd" * 32}, "owner/master mismatch"),
    ({"library": "aa" * 32}, "USDT wallet library mismatch"),
    ({"exotic": False}, "USDT wallet library mismatch"),
    ({"tail": "0"}, "owner/master mismatch"),
    ({"embedded": True}, "owner/master mismatch"),
])
def test_stablecoin_rejects_wrong_identity_or_layout(kwargs, error):
    with pytest.raises(ValueError, match=error):
        historical_jetton_wallet_binding(
            "toncenter", _center_state(**kwargs), **_scope()
        )


def test_pinned_library_is_not_a_generic_jetton_fallback():
    state = _center_state()
    with pytest.raises(ValueError):
        historical_jetton_wallet_binding(
            "toncenter", state, **{**_scope(), "master": "0:" + "dd" * 32}
        )
    with pytest.raises(ValueError, match="StateInit address mismatch"):
        historical_jetton_wallet_binding(
            "toncenter", state, **{**_scope(), "account": "0:" + "dd" * 32}
        )
    assert historical_jetton_wallet_binding(
        "toncenter", {"state": "nonexist"}, **_scope()
    ) is None


def _account_cells(*, library=LIBRARY, balance=17):
    account = _synthetic_holder_wallet()
    # AccountStorage + active StateInit with code/data references.
    state = (
        "1" + _address(account) + "0" * (6 + 3 + 32 + 1)
        + _bits(12, 64) + "0" * 5 + "100110"
    )
    return [
        (state, [1, 2], False),
        (_library_bits(library), [], True),
        (_wallet_data(balance=balance), [], False),
    ]


def _api_state(*, library=LIBRARY, claimed_balance=17, leaf_balance=17,
               last_hash=LAST_HASH, pruned=False):
    # Synthetic pinned Account state and leaf commitments. Raw states
    # match exactly unless a test deliberately alters one of them.
    key = int(_synthetic_holder_wallet()[2:], 16)
    root_hash, state_hash = int("11" * 32, 16), int("22" * 32, 16)

    def block(workchain, seqno):
        return {
            "workchain": workchain, "shard": "8000000000000000",
            "seqno": seqno, "root_hash": f"{root_hash:064x}",
            "file_hash": "22" * 32,
        }

    def proof(workchain, seqno, timestamp):
        state = (
            _bits(0x9023AFE2, 32) + _bits(-239, 32) + "0" * 8
            + _bits(workchain, 32) + "0" * 64 + _bits(seqno, 32)
            + "0" * 32 + _bits(timestamp, 32) + "0" * 98
        )
        leaf = (
            "10" + _bits(256, 9) + _bits(key, 256) + "0" * 10
            + _bits(int(last_hash, 16), 256) + _bits(12, 64)
        )
        attached = _account_cells(
            library=library, balance=leaf_balance
        )
        return _boc([
            (_bits(3, 8) + _bits(root_hash, 256) + "0" * 16, [1], True),
            (_bits(0x11EF55AA, 32) + _bits(-239, 32), [2, 2, 3, 2], False),
            ("", [], False),
            (_bits(4, 8) + "0" * 256 + _bits(state_hash, 256)
             + "0" * 32, [4, 4], True),
            ("", [], False),
            (_bits(3, 8) + _bits(state_hash, 256) + "0" * 16, [6], True),
            (state, [7, 8, 7], False),
            ("", [], False),
            ("1", [9], False),
            (leaf, [10], pruned),
            *[(b, [10 + r for r in refs], exotic)
              for b, refs, exotic in attached],
        ], roots=(0, 5)).hex()

    return {
        "id": block(-1, 100), "shardblk": block(0, 101),
        "shard_proof": proof(-1, 100, 220),
        "proof": proof(0, 101, 215),
        "state": _boc(_account_cells(
            library=library, balance=claimed_balance
        )).hex(),
    }


def test_tonapi_current_usdt_binding_and_library_aware_last_anchor():
    state = _api_state()
    evidence = historical_jetton_wallet_binding(
        "tonapi", state, **_scope()
    )
    assert evidence["account"] == _synthetic_holder_wallet()
    assert evidence["code_hash"] == CODE_COMMITMENT
    assert tonapi_pinned_usdt_last_transaction(
        state, **_scope()
    ) == (LAST_HASH, 12)
    # The ordinary account reader is not relaxed for other assets.
    with pytest.raises(ValueError):
        tonapi_pinned_last_transaction(
            state, account=_scope()["account"], network="mainnet",
            snapshot_utime=220,
        )


@pytest.mark.parametrize("kwargs,error", [
    ({"library": "aa" * 32}, "USDT wallet library mismatch"),
    ({"leaf_balance": 18}, "conflicts with pinned account leaf"),
    ({"last_hash": "00" * 32}, "invalid pinned ShardAccount last transaction"),
    ({"pruned": True}, "pruned or exotic"),
])
def test_tonapi_usdt_anchor_cannot_bypass_pinned_binding(kwargs, error):
    state = _api_state(**kwargs)
    with pytest.raises(ValueError, match=error):
        tonapi_pinned_usdt_last_transaction(state, **_scope())


def test_attested_anchor_dispatch_preserves_other_accounts(monkeypatch):
    from app.domain.ton_provider_schedule import ProviderProgress
    from app.integrations import ton_account_state
    from app.integrations.ton_sdk_pagination import ProviderScan
    from app.integrations.ton_sdk_provider_pass import (
        ProviderPass,
        provider_attested_anchors,
    )

    efhc_master, efhc_wallet = ("0:" + x * 64 for x in "cd")
    state = _api_state()
    head = {
        **state["id"], "global_id": -239, "workchain_id": -1,
        "gen_utime": 220,
    }
    result = ProviderPass(
        "tonapi", masterchain=head,
        wallets={
            "EFHC": {"jetton": {"address": efhc_master},
                     "wallet_address": efhc_wallet},
            "USDT": {"jetton": {"address": MASTER},
                     "wallet_address": _synthetic_holder_wallet()},
        },
        scans={
            cap: ProviderScan((), True, "end_of_history")
            for cap in ("native", "jetton")
        },
    )
    for asset, account in (
        ("native", OWNER), ("EFHC", efhc_wallet),
        ("USDT", _synthetic_holder_wallet()),
    ):
        result.account_state_candidates[asset] = {
            "network": "mainnet", "provider": "tonapi",
            "account": account, "masterchain_seqno": 100,
            "root_hash": "11" * 32, "file_hash": "22" * 32,
            "authenticated": False, "kind": "raw_proof_unverified",
            "response": state,
        }
    result.account_state_candidates["EFHC"]["historical_wallet_binding"] = {
        "account": efhc_wallet, "owner": OWNER, "master": efhc_master,
    }
    result.account_state_candidates["USDT"]["historical_wallet_binding"] = (
        historical_jetton_wallet_binding("tonapi", state, **_scope())
    )
    generic = []

    def ordinary_anchor(response, *, account, network, snapshot_utime):
        generic.append(account)
        return ("44" * 32, 11)

    monkeypatch.setattr(
        ton_account_state, "tonapi_pinned_last_transaction", ordinary_anchor
    )
    kwargs = dict(
        network="mainnet", wallet=OWNER,
        masters={"EFHC": efhc_master, "USDT": MASTER},
        progress={
            cap: ProviderProgress(100, 200)
            for cap in ("native", "jetton")
        },
    )
    anchors = provider_attested_anchors(result, **kwargs)
    assert set(generic) == {OWNER, efhc_wallet}
    assert set(anchors) == {"native", "EFHC", "USDT"}
    assert anchors["USDT"]["anchor_hash"] == LAST_HASH
    assert anchors["USDT"]["anchor_lt"] == 12
    # A previous binding marker cannot authorize a changed/raw state.
    result.account_state_candidates["USDT"]["response"] = _api_state(
        library="aa" * 32
    )
    with pytest.raises(ValueError, match="USDT wallet library mismatch"):
        provider_attested_anchors(result, **kwargs)
