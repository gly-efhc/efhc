from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.domain.ton_provider_schedule import ProviderPassBudget, ProviderProgress
from app.integrations.ton_sdk_pagination import ProviderScan
from app.integrations.ton_sdk_provider_pass import ProviderPass, collect_provider_attested_windows


OWNER = "0:" + "11" * 32
MASTER = "0:" + "22" * 32
WALLET = "0:" + "33" * 32
OWNER_BOC = "te6ccgEBAQEAJAAAQ4ACIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIjA="
WALLET_BOC = "te6ccgEBAQEAJAAAQ4AGZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZnA="


def _reference(seqno, workchain=0):
    return {"workchain": workchain, "shard": "8000000000000000", "seqno": seqno}


def _block(seqno, utime, workchain=0):
    return {
        **_reference(seqno, workchain), "global_id": -239, "gen_utime": str(utime),
        "root_hash": f"{seqno:064x}", "file_hash": f"{seqno + 500:064x}",
        "after_merge": False, "after_split": False, "before_split": False,
        "prev_blocks": [_reference(seqno - 1, workchain)], "tx_count": 1,
    }


def _transaction(seqno, utime):
    return {
        "block_ref": _reference(seqno), "now": utime, "hash": f"{seqno + 1000:064x}",
        "lt": str(seqno + 3000), "account": "0:" + "44" * 32,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("conflict", [
    None, "owner_index", "resume", "wrong_masterchain", "wallet_changed", "master_changed",
    "present", "truncated", "duplicate", "wrong_block", "timestamp", "predecessor", "split", "interval", "cutoff",
])
async def test_toncenter_usdt_zero_window_requires_exact_binding_and_full_shard_history(conflict):
    lower, upper = _block(250, 99, -1), _block(252, 103, -1)
    blocks = {seq: _block(seq, utime) for seq, utime in [(20, 102), (19, 101), (18, 100), (17, 99)]}
    transactions = {seq: [_transaction(seq, utime)] for seq, utime in [(19, 101), (18, 100)]}
    shard_tip = blocks[20].copy()
    shard_tip["masterchain_block_ref"] = _reference(251 if conflict == "interval" else 252, -1)

    async def get_wallet(master, owner_slice, *, seqno):
        assert (master, owner_slice) == (MASTER, OWNER_BOC)
        ref = (lower if seqno == 250 else upper).copy()
        account_boc, master_lt = WALLET_BOC, "400"
        if seqno == 252:
            if conflict == "wrong_masterchain":
                ref["root_hash"] = "ff" * 32
            if conflict == "wallet_changed":
                account_boc = OWNER_BOC
            if conflict == "master_changed":
                master_lt = "401"
        return {
            "block_id": ref, "exit_code": 0, "stack": [["cell", {"bytes": account_boc}]],
            "last_transaction_id": {"hash": "aa" * 32, "lt": master_lt},
        }

    if conflict == "present":
        transactions[19][0]["account"] = WALLET
    if conflict == "truncated":
        transactions[19].clear()
    if conflict == "duplicate":
        transactions[18][0]["hash"] = transactions[19][0]["hash"]
    if conflict == "wrong_block":
        transactions[18][0]["block_ref"] = _reference(17)
    if conflict == "timestamp":
        transactions[18][0]["now"] = 99
    if conflict == "predecessor":
        blocks[19]["prev_blocks"] = [_reference(17)]
    if conflict == "split":
        blocks[19]["after_split"] = True

    reader = SimpleNamespace(
        historical_masterchain_blocks=AsyncMock(side_effect=[{"blocks": [lower]}, {"blocks": [upper]}]),
        historical_shard_interval=AsyncMock(return_value={"blocks": [shard_tip]}),
        historical_jetton_wallet=AsyncMock(side_effect=get_wallet),
        historical_shard_block=AsyncMock(side_effect=lambda seq: {"blocks": [blocks[seq]]}),
        historical_shard_transactions=AsyncMock(side_effect=lambda seq, **kw: {"transactions": transactions[seq]}),
    )
    rows = ({"jetton_master": MASTER},) if conflict == "owner_index" else ()
    scan = ProviderScan(rows, True, "end_of_history")
    result = ProviderPass(
        "toncenter", masterchain={"last": _block(260, 120, -1)}, errors={"wallet:USDT": "ValueError"},
        scans={"native": ProviderScan((), True, "end_of_history"), "jetton": scan},
    )
    progress = ProviderProgress(window_start=100, window_end=101,
                                before_lt=25 if conflict == "resume" else None)
    budget = ProviderPassBudget(0, lambda: 780 if conflict == "cutoff" else 0)
    await collect_provider_attested_windows(
        reader, result, network="mainnet", wallet=OWNER, masters={"USDT": MASTER},
        progress={"jetton": progress}, budget=budget, max_transactions=5,
    )

    assert not result.complete_scan and not result.provider_attested_windows
    assert not result.progress_transitions
    assert result.diagnostic_payload(slot=900, network="mainnet", wallet=OWNER)["coverage_proven"] is False
    if conflict:
        assert not result.zero_operation_windows
        if conflict == "cutoff":
            assert result.admission_closed
            reader.historical_masterchain_blocks.assert_not_awaited()
        else:
            assert result.errors["historical_zero:USDT"] == {
                "owner_index": "owner_transfer_present",
                "resume": "whole_window_required",
                "wrong_masterchain": "getter_snapshot_conflict",
                "wallet_changed": "master_wallet_changed",
                "master_changed": "master_wallet_changed",
                "present": "wallet_or_timestamp_conflict",
                "truncated": "block_transactions_incomplete",
                "duplicate": "transaction_identity_conflict",
                "wrong_block": "transaction_identity_conflict",
                "timestamp": "wallet_or_timestamp_conflict",
                "predecessor": "shard_predecessor_discontinuous",
                "split": "shard_topology_conflict",
                "interval": "shard_interval_conflict",
            }[conflict]
    else:
        evidence = result.zero_operation_windows["USDT"]
        assert evidence["account"] == WALLET and evidence["operation_count"] == 0
        assert evidence["masterchain_lower"] == 250 and evidence["masterchain_upper"] == 252
        assert [row["seqno"] for row in evidence["blocks"]] == [20, 19, 18, 17]
        assert [item.args for item in reader.historical_shard_transactions.await_args_list] == [(19,), (18,)]


def test_usdt_state_can_hash_a_library_reference_without_accepting_it_as_a_payment_cell():
    from app.integrations.ton_jetton_body import _ordinary_commitments, _read_boc

    raw = bytes.fromhex("b5ee9c7201010101002300084202" + "ab" * 32)
    cells, roots = _read_boc(raw, max_bytes=80, max_cells=1, allow_proof_cells=True)
    digest, depth = _ordinary_commitments(cells, root=roots[0], allow_library_cells=True)[0]
    assert digest.hex() == "36799076e2c277eed63f3dabf57c1a62298fed7853652f28136cd51c0e72b253"
    assert depth == 0
    with pytest.raises(ValueError, match="exotic"):
        _ordinary_commitments(cells)
    unrecognized, _ = _read_boc(raw[:13] + b"\x03" + raw[14:], max_bytes=80, max_cells=1,
                                allow_proof_cells=True)
    with pytest.raises(ValueError, match="exotic"):
        _ordinary_commitments(unrecognized, allow_library_cells=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("conflict", [None, "master_changed", "index", "truncated", "membership", "cutoff"])
async def test_tonapi_usdt_zero_uses_its_pinned_minter_and_full_block_lists(monkeypatch, conflict):
    from app.integrations import ton_usdt_zero_window

    def local_block(seqno, utime, workchain=0):
        row = _block(seqno, utime, workchain)
        row["workchain_id"] = row.pop("workchain")
        row["tx_quantity"] = row.pop("tx_count")
        row["prev_refs"] = [f"({workchain},8000000000000000,{seqno - 1})"]
        return row

    lower, upper = local_block(250, 99, -1), local_block(252, 103, -1)
    blocks = {seq: local_block(seq, utime) for seq, utime in [(20, 102), (19, 101), (18, 100), (17, 99)]}
    by_ref = {f"(0,8000000000000000,{seq})": row for seq, row in blocks.items()}
    by_ref.update({"(-1,8000000000000000,250)": lower, "(-1,8000000000000000,252)": upper})
    txref = {k: [{"hash": f"{row['seqno'] + 1000:064x}", "lt": 11, "block": k, "utime": row["gen_utime"],
                  "account": "0:" + "44" * 32}] for k, row in by_ref.items()}
    if conflict == "truncated":
        txref["(0,8000000000000000,19)"] = []
    if conflict == "membership":
        txref["(0,8000000000000000,18)"][0]["block"] = "(0,8000000000000000,17)"
    selected = {250: lower, 252: upper}

    def minter(_, *, snapshot_utime, **kw):
        assert kw == {"master": MASTER, "owner": OWNER, "network": "mainnet"}
        return WALLET, "aa" * 32, 401 if conflict == "master_changed" and snapshot_utime == 103 else 400

    def response(account, *, target_block):
        assert account == MASTER
        seq = int(target_block.split(",")[2])
        ref = selected[seq]
        return {"id": {**_reference(seq, -1), "root_hash": ref["root_hash"], "file_hash": ref["file_hash"]}}

    monkeypatch.setattr(ton_usdt_zero_window, "tonapi_pinned_usdt_wallet", minter)
    reader = SimpleNamespace(
        historical_blocks=AsyncMock(side_effect=[
            {"blocks": [{**lower, "utime": lower["gen_utime"]}]},
            {"blocks": [{**upper, "utime": upper["gen_utime"]}]},
        ]),
        masterchain_blocks=AsyncMock(return_value={"blocks": [upper, blocks[20]]}),
        block=AsyncMock(side_effect=lambda ref: by_ref[ref]),
        raw_account_state=AsyncMock(side_effect=response),
        block_transactions=AsyncMock(side_effect=lambda ref: {"transactions": txref[ref]}),
    )
    rows = ({"jetton": {"address": MASTER}},) if conflict == "index" else ()
    result = ProviderPass(
        "tonapi", masterchain=local_block(260, 120, -1), errors={"wallet:USDT": "ValueError"},
        scans={"native": ProviderScan((), True, "end_of_history"),
               "jetton": ProviderScan(rows, True, "end_of_history")},
    )
    budget = ProviderPassBudget(0, lambda: 780 if conflict == "cutoff" else 0)
    await collect_provider_attested_windows(
        reader, result, network="mainnet", wallet=OWNER, masters={"USDT": MASTER},
        progress={"jetton": ProviderProgress(100, 101)}, budget=budget, max_transactions=5,
    )
    assert not result.complete_scan and not result.provider_attested_windows and not result.progress_transitions
    if conflict:
        assert not result.zero_operation_windows
        if conflict == "cutoff":
            assert result.admission_closed
        else:
            assert result.errors["historical_zero:USDT"] == {
                "master_changed": "master_wallet_changed",
                "index": "owner_transfer_present",
                "truncated": "block_transactions_incomplete",
                "membership": "transaction_identity_conflict",
            }[conflict]
    else:
        evidence = result.zero_operation_windows["USDT"]
        assert evidence["provider"] == "tonapi" and evidence["account"] == WALLET
        assert evidence["operation_count"] == 0
        assert [row["seqno"] for row in evidence["blocks"]] == [20, 19, 18, 17]
        assert [item.args for item in reader.block_transactions.await_args_list] == [
            ("(0,8000000000000000,19)",), ("(0,8000000000000000,18)",),
        ]
