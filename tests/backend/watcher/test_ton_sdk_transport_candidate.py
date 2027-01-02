"""SDK transport contract and UTC phase arithmetic, no real money or network."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.integrations.ton_sdk_transport import (
    TonapiSdkReader,
    ToncenterSdkReader,
    _network_id,
    _reject_redirect,
    _validate_timeout,
)
from app.scheduler.ton_provider_schedule import (
    ProviderProgress, ProviderScope, due_provider_slot, latest_due_slot,
)
from app.services import scheduler_maintenance_service as maintenance


@pytest.mark.asyncio
async def test_tonapi_uses_distinct_sdk_cursor_methods():
    payload = {"operations": [{"amount": "123456789123456789"}]}
    response = Mock()
    response.model_dump.return_value = payload
    jetton = AsyncMock(return_value=response)
    native = AsyncMock(return_value=response)
    reader = TonapiSdkReader(SimpleNamespace(
        accounts=SimpleNamespace(get_account_jettons_history=jetton),
        blockchain=SimpleNamespace(get_account_transactions=native),
    ))
    assert await reader.jetton_page("address", limit=200, before_lt=123) == payload
    assert await reader.native_page("address", limit=200, before_lt=456) == payload
    jetton.assert_awaited_once_with(
        account_id="address", limit=200, before_lt=123,
    )
    native.assert_awaited_once_with(
        account_id="address", limit=200, before_lt=456, sort_order="desc",
    )
    response.model_dump.assert_called_with(mode="python", exclude_unset=True)


@pytest.mark.asyncio
async def test_tonapi_exact_transaction_uses_existing_sdk_resource():
    response = Mock()
    response.model_dump.return_value = {"hash": "11"*32}
    get = AsyncMock(return_value=response)
    reader = TonapiSdkReader(SimpleNamespace(blockchain=SimpleNamespace(get_transaction=get)))
    assert await reader.exact_transaction("11"*32) == {"hash": "11"*32}
    get.assert_awaited_once_with(transaction_id="11"*32)


@pytest.mark.asyncio
async def test_toncenter_uses_v3_bounded_window_and_offset():
    rows = [{"source": "address", "destination": "peer"},
            {"source": "peer", "destination": "address"}]
    response = Mock()
    response.model_dump.return_value = {"jetton_transfers": rows}
    jetton = AsyncMock(return_value=response)
    native = AsyncMock(return_value=response)
    reader = ToncenterSdkReader(SimpleNamespace(v3=SimpleNamespace(
        jettons=SimpleNamespace(get_jetton_transfers=jetton),
        blockchain=SimpleNamespace(get_transactions=native),
    )))
    kwargs = dict(limit=200, offset=0, start_utime=1000, end_utime=2000, start_lt=42, end_lt=42)
    assert await reader.jetton_page("address", **kwargs) == {"jetton_transfers": rows}
    await reader.native_page("address", **kwargs)
    jetton.assert_awaited_once_with(
        owner_address=["address"], sort="desc", **kwargs,
    )
    native.assert_awaited_once_with(account=["address"], sort="desc", **kwargs)


@pytest.mark.asyncio
async def test_redirect_is_rejected_before_following():
    with pytest.raises(RuntimeError, match="redirect rejected"):
        await _reject_redirect(Mock(), Mock(), Mock())


def test_network_mapping_is_mainnet_only():
    assert _network_id("mainnet") == -239
    with pytest.raises(ValueError):
        _network_id("testnet")


def test_unknown_network_is_rejected():
    with pytest.raises(ValueError):
        _network_id("unknown")


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_invalid_timeout_is_rejected(timeout):
    with pytest.raises(ValueError):
        _validate_timeout(timeout)


@pytest.mark.parametrize("now,tonapi,toncenter", [
    (0, 0, None), (899, 0, None), (900, 0, 900),
    (1799, 0, 900), (1800, 1800, 900), (2700, 1800, 2700),
    (86400, 86400, 85500), (86401, 86400, 85500),
    (87300, 86400, 87300),
])
def test_independent_absolute_slots(now, tonapi, toncenter):
    assert latest_due_slot("tonapi", now) == tonapi
    assert latest_due_slot("toncenter", now) == toncenter


def _scope(provider="tonapi", capability="native", network="mainnet"):
    return ProviderScope(network, provider, "0:" + "a" * 64, capability)


def test_progress_scope_separation_and_capacity():
    scopes = [_scope(), _scope("toncenter"), _scope(capability="jetton"),
              ProviderScope("mainnet", "tonapi", "0:" + "b" * 64, "native")]
    with pytest.raises(ValueError):
        _scope(network="testnet")
    assert len({s.key for s in scopes}) == 4
    assert all(len(s.key) <= 128 for s in scopes)
    assert scopes[0].advisory_keys != scopes[1].advisory_keys
    assert scopes[0].advisory_keys == scopes[2].advisory_keys
    assert scopes[0].advisory_keys != scopes[3].advisory_keys


def test_progress_roundtrip_and_resume_does_not_advance_coverage():
    scope = _scope()
    first = ProviderProgress(100, 200)
    second = first.resume(scope, before_lt=42)
    assert ProviderProgress.decode(scope, second.encode(scope)) == second
    assert second.covered_until is None and second.last_completed_slot is None
    assert second.revision == 1
    with pytest.raises(ValueError):
        second.resume(scope, before_lt=42)
    with pytest.raises(ValueError):
        ProviderProgress.decode(_scope("toncenter"), second.encode(scope))


def test_center_exclusive_lt_cursor_and_replay_without_coverage():
    scope = _scope("toncenter")
    initial = ProviderProgress(100, 200)
    state = initial.resume(scope, before_lt=42)
    assert ProviderProgress.decode(scope, state.encode(scope)) == state
    assert state.replay_uncovered(scope) == ProviderProgress(100, 200, revision=2)
    with pytest.raises(ValueError):
        initial.resume(scope, before_lt=2**63)
    with pytest.raises(ValueError):
        initial.replay_uncovered(scope)


def test_missed_slots_coalesce_without_marking_success():
    scope = _scope()
    progress = ProviderProgress(100, 200, last_completed_slot=1800)
    assert due_provider_slot(scope, progress, 1801) is None
    assert due_provider_slot(scope, progress, 7201) == 7200
    assert progress.last_completed_slot == 1800


@pytest.mark.asyncio
async def test_progress_persistence_cas_and_no_commit(monkeypatch):
    scope = _scope()
    db = AsyncMock()
    cas = AsyncMock(side_effect=[True, False])
    monkeypatch.setattr(maintenance.crud, "compare_set_ton_provider_progress", cas)
    first = ProviderProgress(100, 200)
    assert await maintenance.stage_provider_continuation(db, scope, expected=None, progress=first)
    second = first.resume(scope, before_lt=42)
    assert not await maintenance.stage_provider_continuation(
        db, scope, expected=first.encode(scope), progress=second)
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_progress_cannot_invent_coverage_or_completed_slot(monkeypatch):
    scope = _scope()
    cas = AsyncMock()
    monkeypatch.setattr(maintenance.crud, "compare_set_ton_provider_progress", cas)
    first = ProviderProgress(100, 200)
    with pytest.raises(ValueError):
        await maintenance.stage_provider_continuation(
            AsyncMock(), scope, expected=first.encode(scope),
            progress=ProviderProgress(100, 200, covered_until=100, before_lt=42, revision=1))
    cas.assert_not_awaited()


@pytest.mark.asyncio
async def test_provider_candidate_slots_do_not_wait_for_peer():
    import asyncio
    from app.services.scheduler_service import SchedulerService

    scheduler = SchedulerService()
    entered, release = asyncio.Event(), asyncio.Event()
    async def slow(slot, budget):
        entered.set()
        await release.wait()
    fast = AsyncMock()
    scheduler.register_ton_candidate_pair(tonapi=slow, toncenter=fast)
    a = asyncio.create_task(scheduler._run_ton_candidate_slot("tonapi", 1800))
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        await scheduler._run_ton_candidate_slot("toncenter", 2700)
        assert fast.await_args.args[0] == 2700
        assert not a.done()
    finally:
        release.set()
        await a


@pytest.mark.asyncio
async def test_provider_pass_scans_both_capabilities_even_if_first_fails():
    from app.integrations.ton_sdk_provider_pass import run_provider_pass

    reader = SimpleNamespace(
        masterchain_head=AsyncMock(return_value={}),
        jetton_wallet=AsyncMock(return_value={}),
        native_page=AsyncMock(side_effect=RuntimeError("synthetic")),
        jetton_page=AsyncMock(return_value={"operations": []}),
    )
    wallet = "0:" + "a" * 64
    result = await run_provider_pass(
        reader, provider="tonapi", network="mainnet", wallet=wallet,
        masters={"EFHC": "0:" + "b" * 64, "USDT": "0:" + "c" * 64},
        progress={"native": ProviderProgress(100, 200), "jetton": ProviderProgress(100, 200)},
        limit=10, max_pages=2,
    )
    assert result.errors["native"] == "RuntimeError"
    assert result.scans["jetton"].exhausted
    assert not result.complete_scan
    assert reader.jetton_wallet.await_count == 2


@pytest.mark.parametrize("finality", ["pending", "confirmed", "unknown", None])
def test_center_finality_observation_requires_explicit_finalized(finality):
    from app.integrations.ton_sdk_evidence import toncenter_finality_observation

    h = "12" * 32
    page = {"transactions": [{"hash": h, "finality": finality, "mc_block_seqno": 3}]}
    with pytest.raises(ValueError):
        toncenter_finality_observation(page, h)
    page["transactions"][0]["finality"] = "finalized"
    assert toncenter_finality_observation(page, h) == 3


def test_provider_slots_48_each_per_utc_day():
    from app.scheduler.ton_provider_schedule import PHASE_SEC, PERIOD_SEC

    slots = {provider: list(range(phase, 86400, PERIOD_SEC))
             for provider, phase in PHASE_SEC.items()}
    assert len(slots["tonapi"]) == len(slots["toncenter"]) == 48
    assert sorted(slots["tonapi"] + slots["toncenter"]) == list(range(0, 86400, 900))


@pytest.mark.asyncio
@pytest.mark.parametrize("provider,center_wallet_error", [
    ("tonapi", None), ("toncenter", None), ("toncenter", "empty"), ("toncenter", "wrong_owner"),
])
async def test_both_providers_run_full_history_and_wallet_checks(provider, center_wallet_error):
    from app.integrations.ton_sdk_provider_pass import run_provider_pass

    wallet = "0:" + "a" * 64
    efhc_master = "0:" + "b" * 64
    usdt_master = "0:" + "c" * 64
    indexed_wallet = "0:" + "d" * 64

    async def lookup(owner, master):
        if provider == "tonapi":
            return {"jetton": {"address": master}, "wallet_address": indexed_wallet}
        if master == usdt_master and center_wallet_error == "empty":
            return {"jetton_wallets": []}
        if master == usdt_master and center_wallet_error == "wrong_owner":
            owner = indexed_wallet
        return {"jetton_wallets": [{"owner": owner, "jetton": master, "address": indexed_wallet}]}

    native = AsyncMock(return_value={"transactions": []})
    jetton = AsyncMock(return_value={"operations" if provider == "tonapi" else "jetton_transfers": []})
    reader = SimpleNamespace(masterchain_head=AsyncMock(return_value={}),
                             jetton_wallet=AsyncMock(side_effect=lookup),
                             native_page=native, jetton_page=jetton)
    result = await run_provider_pass(
        reader, provider=provider, network="mainnet", wallet=wallet,
        masters={"EFHC": efhc_master, "USDT": usdt_master},
        progress={"native": ProviderProgress(100, 200), "jetton": ProviderProgress(100, 200)},
        limit=10, max_pages=2,
    )
    if center_wallet_error:
        assert not result.complete_scan
        assert result.errors == {"wallet:USDT": (
            "JettonWalletNotIndexed" if center_wallet_error == "empty" else "ValueError"
        )}
        assert set(result.wallets) == {"EFHC", "USDT"}
    else:
        assert result.complete_scan
    assert all(scan.exhausted for scan in result.scans.values())
    assert not result.observations
    reader.masterchain_head.assert_awaited_once()
    assert reader.jetton_wallet.await_count == 2
    native.assert_awaited_once()
    jetton.assert_awaited_once()


def test_candidate_diagnostics_never_become_financial_dto():
    import json
    from app.integrations.ton_sdk_provider_pass import ProviderPass
    result = ProviderPass("tonapi", observations=[
        {"capability": "native", "raw": {"hash": "a"}, "observation": object(),
         "reason": "not_qualified", "qualified": False},
    ])
    payload = json.loads(json.dumps(result.diagnostic_payload(
        slot=1800, network="mainnet", wallet="0:" + "a" * 64)))
    assert payload["settlement_allowed"] is False
    assert payload["coverage_proven"] is False
    assert payload["observations"][0]["raw"] == {"hash": "a"}
    assert "observation" not in payload["observations"][0]


@pytest.mark.asyncio
async def test_candidate_pair_binds_same_watcher_entry(monkeypatch):
    from app.services import watcher_service
    from app.services.scheduler_service import SchedulerService
    run = AsyncMock()
    monkeypatch.setattr(watcher_service, "run_sdk_candidate_pass", run)
    scheduler = SchedulerService()
    scheduler.register_ton_watcher_qualification(
        window_start=100, window_end=200, limit=10, max_pages=2)
    await scheduler._run_ton_candidate_slot("tonapi", 1800)
    await scheduler._run_ton_candidate_slot("toncenter", 2700)
    assert [c.kwargs["provider"] for c in run.await_args_list] == ["tonapi", "toncenter"]
    assert [c.kwargs["slot"] for c in run.await_args_list] == [1800, 2700]
    assert all(c.kwargs["window_start"] == 100 for c in run.await_args_list)
    assert all(c.kwargs["settlement_references"] is None for c in run.await_args_list)


@pytest.mark.parametrize("elapsed,allowed", [(779, True), (779.999, True), (780, False), (781, False)])
def test_provider_admission_boundary(elapsed, allowed):
    from app.scheduler.ton_provider_schedule import ProviderPassBudget, RequestAdmissionClosed
    budget = ProviderPassBudget(100, lambda: 100 + elapsed)
    assert budget.admission_open is allowed
    if allowed:
        budget.require_admission()
    else:
        with pytest.raises(RequestAdmissionClosed):
            budget.require_admission()


@pytest.mark.asyncio
async def test_http_trace_denies_new_requests_at_cutoff():
    from app.integrations.ton_sdk_transport import _trace_config
    from app.scheduler.ton_provider_schedule import ProviderPassBudget, RequestAdmissionClosed
    now = [779.0]
    config = _trace_config(ProviderPassBudget(0, lambda: now[0]))
    await config.on_request_start[0](None, None, None)
    now[0] = 780
    with pytest.raises(RequestAdmissionClosed):
        await config.on_request_start[0](None, None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["tonapi", "toncenter"])
async def test_inflight_page_finishes_and_no_next_request(provider):
    from app.integrations.ton_sdk_provider_pass import run_provider_pass
    from app.scheduler.ton_provider_schedule import ProviderPassBudget

    now = [779.0]
    async def native(**kwargs):
        now[0] = 841.0
        return {"transactions": [{"lt": 12, "utime": 110, "now": 110, "hash": "a"}]}
    native_call = AsyncMock(side_effect=lambda *args, **kwargs: None)
    async def received(*args, **kwargs):
        return await native(**kwargs)
    native_call.side_effect = received
    reader = SimpleNamespace(
        masterchain_head=AsyncMock(return_value={}), jetton_wallet=AsyncMock(return_value={}),
        native_page=native_call, jetton_page=AsyncMock(), trace_by_transaction=AsyncMock(),
    )
    wallet = "0:" + "a" * 64
    result = await run_provider_pass(
        reader, provider=provider, network="mainnet", wallet=wallet,
        masters={"EFHC": "0:" + "b" * 64, "USDT": "0:" + "c" * 64},
        progress={"native": ProviderProgress(100, 200), "jetton": ProviderProgress(100, 200)},
        limit=1, max_pages=3, budget=ProviderPassBudget(0, lambda: now[0]),
    )
    assert result.admission_closed and not result.complete_scan
    assert result.scans["native"].reason == "admission_cutoff"
    assert len(result.scans["native"].records) == 1
    assert result.observations[0]["reason"] == "admission_cutoff"
    assert result.scans["native"].next_before_lt is None
    native_call.assert_awaited_once()
    reader.jetton_page.assert_not_awaited()
    reader.trace_by_transaction.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("elapsed,warn", [(780, False), (840, False), (840.001, True), (901, True)])
async def test_scheduler_drains_callback_and_warns_only_over_threshold(monkeypatch, elapsed, warn):
    from app.services.scheduler_service import SchedulerService
    from app.scheduler.ton_provider_schedule import ProviderPassBudget

    now = [0.0]
    monkeypatch.setattr(ProviderPassBudget, "start", classmethod(lambda cls: cls(0, lambda: now[0])))
    warning = AsyncMock()
    monkeypatch.setattr(maintenance, "record_provider_pass_warning", warning)
    completed = []
    async def work(slot, budget):
        now[0] = elapsed
        completed.append(slot)
        return SimpleNamespace(complete_scan=False)
    scheduler = SchedulerService()
    scheduler.register_ton_candidate_pair(tonapi=work, toncenter=work)
    await scheduler._run_ton_candidate_slot("tonapi", 1800)
    assert completed == [1800]
    assert scheduler._ton_candidate_results["tonapi"] == "partial"
    assert warning.await_count == int(warn)
    if warn:
        assert warning.await_args.kwargs["elapsed"] == elapsed
        assert warning.await_args.kwargs["provider"] == "tonapi"
        assert warning.await_args.kwargs["slot"] == 1800


@pytest.mark.asyncio
@pytest.mark.parametrize("elapsed,expect_write", [(840.0, False), (840.001, True), (901.0, True)])
async def test_overrun_warning_persists_diagnostic_only(monkeypatch, elapsed, expect_write):
    import json
    from contextlib import asynccontextmanager
    from app.core import database_core

    db = AsyncMock()
    insert = AsyncMock()
    @asynccontextmanager
    async def fake_session():
        yield db
    monkeypatch.setattr(database_core, "db_session", fake_session)
    monkeypatch.setattr(maintenance.crud, "insert_ton_candidate_diagnostic", insert)
    await maintenance.record_provider_pass_warning(
        provider="toncenter", slot=2700, elapsed=elapsed, outcome="partial")
    assert insert.await_count == int(expect_write)
    assert db.commit.await_count == int(expect_write)
    if expect_write:
        params = insert.await_args.args[1]
        assert params["status"] == "warning"
        assert params["task_name"] == "ton_sdk_candidate_toncenter"
        payload = json.loads(params["payload"])
        assert payload["duration_seconds"] == elapsed
        assert payload["slot"] == 2700
        assert payload["coverage_proven"] is False


@pytest.mark.asyncio
async def test_warning_write_failure_rolls_back(monkeypatch):
    from contextlib import asynccontextmanager
    from app.core import database_core

    db = AsyncMock()
    @asynccontextmanager
    async def fake_session():
        yield db
    monkeypatch.setattr(database_core, "db_session", fake_session)
    monkeypatch.setattr(maintenance.crud, "insert_ton_candidate_diagnostic",
                        AsyncMock(side_effect=RuntimeError("synthetic write failure")))
    with pytest.raises(RuntimeError):
        await maintenance.record_provider_pass_warning(
            provider="tonapi", slot=1800, elapsed=841, outcome="partial")
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_same_provider_cannot_overlap_but_peer_can():
    import asyncio
    from app.services.scheduler_service import SchedulerService

    entered, release = asyncio.Event(), asyncio.Event()
    calls = []
    async def slow(slot, budget):
        calls.append(slot)
        entered.set()
        await release.wait()
    fast = AsyncMock()
    scheduler = SchedulerService()
    scheduler.register_ton_candidate_pair(tonapi=slow, toncenter=fast)
    active = asyncio.create_task(scheduler._run_ton_candidate_slot("tonapi", 1800))
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        await scheduler._run_ton_candidate_slot("tonapi", 3600)
        await scheduler._run_ton_candidate_slot("toncenter", 2700)
        assert calls == [1800]
        assert fast.await_count == 1
    finally:
        release.set()
        await active

@pytest.mark.asyncio
async def test_sdk_accounted_continuation_cas_requires_all_durable_rows(monkeypatch):
    from app.integrations.ton_sdk_pagination import ProviderScan
    from app.integrations.ton_sdk_provider_pass import ProviderPass
    from app.services import watcher_service as watcher
    scope = _scope()
    progress = ProviderProgress(100, 200)
    row = {"lt": 50}
    result = ProviderPass("tonapi", scans={"native": ProviderScan((row,), False, "page_budget", 50)},
                          observations=[{"capability": "native", "raw": row, "accounted_readback": False}])
    cas = AsyncMock(return_value=True)
    monkeypatch.setattr(maintenance, "stage_provider_continuation", cas)
    db = AsyncMock()
    assert not await watcher._stage_sdk_accounted_continuation(db, result, scope, progress)
    cas.assert_not_awaited()
    result.observations[0]["accounted_readback"] = True
    assert await watcher._stage_sdk_accounted_continuation(db, result, scope, progress)
    assert cas.await_args.kwargs["expected"] == progress.encode(scope)
    next_state = cas.await_args.kwargs["progress"]
    assert next_state.before_lt == 50 and next_state.covered_until is None
    assert next_state.last_completed_slot is None
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()
    result.admission_closed = True
    assert not await watcher._stage_sdk_accounted_continuation(db, result, scope, progress)


def test_sdk_accounted_readback_requires_exact_history_and_claim():
    from datetime import datetime, UTC
    from app.integrations.ton_sdk_evidence import native_observation
    from app.services.watcher_service import _sdk_row_matches_accounted
    source, dest = ("0:"+x*64 for x in "ab")
    h = "11"*32
    obs = native_observation("tonapi", {"hash": h, "lt": 10, "utime": 100,
        "account": dest, "success": True, "aborted": False,
        "in_msg": {"hash": "22"*32, "source": source, "destination": dest,
                   "value": 9, "msg_type": "int_msg", "bounced": False}}, expected_account=dest)
    time = datetime.fromtimestamp(100, UTC)
    item = {"observation": obs, "capability": "native", "block_membership": True,
            "native_payload_class": "text_comment_candidate", "memo": "memo",
            "historical_identity": {"status": "historical_key_found_requires_equivalence",
                "matches": [{"origin": origin, "stored_tx_hash": h} for origin in ("claim", "inbox")]}}
    stored = {"tx_hash": h, "from_address": source, "to_address": dest, "memo": "memo",
              "status": "credited", "trusted_operation_at": time, "claim_time": time,
              "claim_first_seen": time, "claim_owner": 1234567890,
              "meta": {"transport_version": 2, "asset": "TON", "financial_asset": "TON",
                       "token_decimals": 9, "amount_atomic": "9"}}
    assert _sdk_row_matches_accounted(item, stored)
    for change in ({"claim_time": None}, {"claim_owner": None}, {"status": "pending_manual"},
                   {"memo": "different"}, {"tx_hash": "33"*32},
                   {"meta": {**stored["meta"], "amount_atomic": "10"}}):
        assert not _sdk_row_matches_accounted(item, {**stored, **change})
    assert not _sdk_row_matches_accounted({**item, "block_membership": False}, stored)

def test_sdk_center_sender_alias_reads_only_exact_committed_receiver():
    from datetime import datetime, UTC
    from app.integrations.ton_sdk_evidence import jetton_observation
    from app.services.watcher_service import _sdk_row_matches_accounted
    source, dest, master = ("0:" + x*64 for x in "abc")
    sender, receiver, notice = ("11"*32, "22"*32, "33"*32)
    obs = jetton_observation("toncenter", {"transaction_hash": sender,
        "transaction_lt": 10, "transaction_now": 100, "source": source,
        "destination": dest, "jetton_master": master, "amount": "100000000"})
    when = datetime.fromtimestamp(100, UTC)
    path = {"source_transaction": sender, "sender_tx": sender, "receiver_tx": receiver,
            "notification_tx": notice, "internal_body_agreement": True,
            "notification_body_agreement": True}
    identity = {"status": "historical_key_found_requires_equivalence",
                "matches": [{"origin": origin, "stored_tx_hash": receiver}
                            for origin in ("claim", "inbox")]}
    item = {"capability": "jetton", "observation": obs, "asset": "EFHC",
            "block_membership": True, "historical_identity": identity, "jetton_path": path,
            "path_finality": {sender: 10, receiver: 11, notice: 11},
            "jetton_payload": {"payload_kind": "text", "atomic": 100000000,
                               "sender": source, "memo": "memo"}}
    stored = {"tx_hash": receiver, "from_address": source, "to_address": dest,
              "memo": "memo", "status": "credited", "trusted_operation_at": when,
              "claim_time": when, "claim_first_seen": when, "claim_owner": 1234567890,
              "meta": {"transport_version": 2, "asset": "JETTON", "financial_asset": "EFHC",
                       "token_decimals": 8, "amount_atomic": "100000000", "jetton_master": master}}
    assert _sdk_row_matches_accounted(item, stored)
    # The same previously qualified sender-to-receiver mapping must work
    # in the isolated shared settlement bridge without rekeying the legacy row.
    from decimal import Decimal
    from dataclasses import replace
    from app.contracts.ton_watcher_contract import TonAPIEvent
    from app.services.watcher_service import _sdk_verified_incoming
    legacy = TonAPIEvent(receiver, source, dest, Decimal(0), "memo", 100,
                         "JETTON", master, Decimal(100000000))
    assert _sdk_verified_incoming(item, legacy_reference=legacy).tx_hash == receiver
    with pytest.raises(ValueError):
        _sdk_verified_incoming(item, legacy_reference=replace(legacy, tx_hash=notice))
    for change in ({"path_finality": {sender: 10, receiver: 11}},
                   {"path_finality": {sender: 10, receiver: True, notice: 11}},
                   {"jetton_path": {**path, "sender_tx": notice}},
                   {"jetton_path": {**path, "internal_body_agreement": False}},
                   {"jetton_path": {**path, "notification_body_agreement": False}},
                   {"jetton_payload": {**item["jetton_payload"], "memo": "wrong"}}):
        assert not _sdk_row_matches_accounted({**item, **change}, stored)
        with pytest.raises(ValueError):
            _sdk_verified_incoming({**item, **change}, legacy_reference=legacy)
    assert not _sdk_row_matches_accounted(item, {**stored, "tx_hash": notice})
    assert not _sdk_row_matches_accounted(item, {**stored, "claim_time": None})

def test_sdk_window_diagnostic_keeps_every_unresolved_chain_row():
    from types import SimpleNamespace
    from app.services.watcher_service import _sdk_window_accounting_diagnostic
    account = "0:"+"a"*64
    h1,h2,h3 = ("11"*32,"22"*32,"33"*32)
    def observation(h, accounted):
        return {"capability":"native", "observation":SimpleNamespace(
                    provider="tonapi",destination=account,hash_binary=bytes.fromhex(h)),
                "block_membership":True, "accounted_readback":accounted,
                "historical_identity":{"status":"historical_key_found_requires_equivalence",
                    "matches":[{"origin":origin,"stored_tx_hash":h}
                               for origin in ("claim","inbox")]}}
    items = [observation(h1,True), observation(h2,False)]
    args = dict(provider="tonapi",capability="native",account=account,
                matched=(h1,h2),unresolved=(h3,),observations=items)
    assert _sdk_window_accounting_diagnostic(**args) == {
        "accounted":(h1,), "unresolved":(h2,h3), "coverage_proven":False}
    import pytest
    for change in ({"unresolved":(h1,)},{"observations":[items[0],items[0]]}):
        with pytest.raises(ValueError):
            _sdk_window_accounting_diagnostic(**{**args,**change})
    receiver_item = {"capability":"jetton","observation":SimpleNamespace(provider="toncenter"),
                     "jetton_path":{"recipient_wallet":account,"receiver_tx":h1},
                     "block_membership":True,"accounted_readback":True,
                     "historical_identity":items[0]["historical_identity"]}
    assert _sdk_window_accounting_diagnostic(provider="toncenter",capability="jetton",
        account=account,matched=(h1,),unresolved=(h3,),observations=[receiver_item]) == {
            "accounted":(h1,), "unresolved":(h3,), "coverage_proven":False}

@pytest.mark.asyncio
async def test_account_state_sdk_readers_keep_proof_candidate_and_indexed_state_distinct():
    raw = AsyncMock(return_value={"proof":"example","state":"example"})
    head = AsyncMock(return_value={"last":{"seqno":123}})
    reader = TonapiSdkReader(SimpleNamespace(lite_server=SimpleNamespace(
        get_raw_account_state=raw,get_raw_masterchain_info=head)))
    assert await reader.raw_masterchain_head() == {"last":{"seqno":123}}
    assert await reader.raw_account_state("account",target_block="block") == {"proof":"example","state":"example"}
    raw.assert_awaited_once_with(account_id="account",target_block="block")
    with pytest.raises(ValueError):
        await reader.raw_account_state("account",target_block="")
    model = Mock()
    model.model_dump.return_value = {"last_transaction_id":{"lt":"12"}}
    hist, indexed = AsyncMock(return_value=model), AsyncMock(return_value=model)
    run_method, blocks = AsyncMock(return_value=model), AsyncMock(return_value=model)
    center = ToncenterSdkReader(SimpleNamespace(v2=SimpleNamespace(accounts=SimpleNamespace(
        get_address_information=hist), runmethod=SimpleNamespace(run_get_method=run_method)),
        v3=SimpleNamespace(accounts=SimpleNamespace(get_account_states=indexed),
                           blockchain=SimpleNamespace(get_blocks=blocks))))
    await center.historical_account_state("account",seqno=123)
    await center.indexed_account_state("account")
    hist.assert_awaited_once_with(address="account",seqno=123)
    indexed.assert_awaited_once_with(address=["account"],include_boc=True)
    await center.historical_jetton_wallet("master", "owner-slice", seqno=123)
    await center.historical_shard_interval(123, limit=9)
    run_method.assert_awaited_once_with(address="master", method="get_wallet_address",
                                         stack=[["tvm.Slice", "owner-slice"]], seqno=123)
    blocks.assert_awaited_once_with(workchain=0, shard="8000000000000000", mc_seqno=123, limit=9, offset=0)
    with pytest.raises(ValueError):
        await center.historical_account_state("account",seqno=True)



@pytest.mark.parametrize("provider", ["tonapi", "toncenter"])
@pytest.mark.parametrize("conflict", [None, "body", "lt", "ambiguous"])
def test_native_notification_uses_exact_jetton_witness_after_skipped_compute(provider, conflict):
    from copy import deepcopy
    from app.integrations.ton_sdk_provider_pass import (
        ProviderPass, _classify_linked_jetton_notifications,
    )

    wallet = "0:" + "a" * 64
    recipient_jetton_wallet = "0:" + "b" * 64
    key = "12" * 32
    message = {
        "source": recipient_jetton_wallet, "destination": wallet,
        "bounced": False, "value": "1", "hash": "34" * 32,
    }
    if provider == "tonapi":
        message.update(op_code="0x7362d09c", raw_body="validated body")
        trace = {"utime": 123, "success": False, "aborted": True}
    else:
        message.update(opcode="0x7362d09c", message_content={"body": "validated body"})
        trace = {"now": 123, "description": {"aborted": True}}
    trace.update(account=wallet, hash=key, lt="100", in_msg=message)
    row = deepcopy(trace)
    if conflict == "body":
        if provider == "tonapi":
            row["in_msg"]["raw_body"] = "different body"
        else:
            row["in_msg"]["message_content"]["body"] = "different body"
    elif conflict == "lt":
        row["lt"] = "101"

    result = ProviderPass(provider, observations=[
        {"capability": "native", "raw": row, "reason": "ValueError", "qualified": False},
    ])
    _classify_linked_jetton_notifications(
        result, wallet, {key: None if conflict == "ambiguous" else (trace, 42)},
    )

    observed = result.observations[0]
    assert "observation" not in observed
    assert observed["qualified"] is False
    if conflict is None:
        assert observed["nondeposit_class"] == "jetton_protocol_value"
        assert observed["reason"] == "nondeposit_evidence_requires_durable_disposition"
        assert observed["path_finality"] == {key: 42}
    else:
        assert observed["reason"] == "ValueError"
        assert "block_membership" not in observed


def test_watcher_transport_dto_contract_preserves_legacy_identity():
    from dataclasses import asdict, fields
    from decimal import Decimal
    from app.contracts.ton_watcher_contract import IncomingTx, TonAPIEvent
    from app.integrations.ton_api import TonAPIEvent as LegacyEvent
    from app.services.watcher_service import IncomingTx as WatcherTx

    assert LegacyEvent is TonAPIEvent
    assert WatcherTx is IncomingTx
    assert [f.name for f in fields(IncomingTx)] == [f.name for f in fields(TonAPIEvent)]
    args = ("hash", "source", "destination", Decimal("0.01"), "memo", 123)
    assert asdict(IncomingTx(*args)) == asdict(TonAPIEvent(*args))
    assert IncomingTx(*args) != TonAPIEvent(*args)


@pytest.mark.parametrize("conflict", [None, "not_accounted", "wrong_receiver", "duplicate", "message", "finality"])
def test_linked_notification_disposition_allows_only_accounted_cursor(conflict):
    from types import SimpleNamespace
    from copy import deepcopy
    from app.integrations.ton_sdk_provider_pass import ProviderPass
    from app.integrations.ton_sdk_pagination import ProviderScan
    from app.services import watcher_service as watcher
    scope = _scope()
    owner, wallet = scope.wallet, "0:" + "b" * 64
    sender, receiver, notice, message = ("11"*32, "22"*32, "33"*32, "44"*32)
    msg = {"hash": message, "source": wallet, "destination": owner,
           "raw_body": "same", "bounced": False}
    raw = {"hash": notice, "account": owner, "in_msg": deepcopy(msg)}
    native = {"capability": "native", "raw": raw, "block_membership": True,
              "nondeposit_class": "jetton_protocol_value",
              "native_payload_class": "jetton_protocol_value",
              "path_finality": {notice: 42}}
    jetton = {"capability": "jetton", "observation": SimpleNamespace(
                  provider="tonapi", destination=owner),
              "transfer_direction": "incoming", "block_membership": True,
              "accounted_readback": True,
              "jetton_path": {"sender_tx": sender, "receiver_tx": receiver,
                  "notification_tx": notice, "notification_message": message,
                  "recipient_wallet": wallet, "notification": msg,
                  "internal_body_agreement": True, "notification_body_agreement": True},
              "path_finality": {sender: 40, receiver: 41, notice: 42},
              "historical_identity": {"status": "historical_key_found_requires_equivalence",
                  "matches": [{"origin": origin, "stored_tx_hash": receiver}
                              for origin in ("claim", "inbox")]}}
    items = [native, jetton]
    if conflict == "not_accounted":
        jetton["accounted_readback"] = False
    elif conflict == "wrong_receiver":
        jetton["historical_identity"]["matches"][0]["stored_tx_hash"] = sender
    elif conflict == "duplicate":
        items.append(jetton)
    elif conflict == "message":
        raw["in_msg"]["raw_body"] = "different"
    elif conflict == "finality":
        native["path_finality"] = {notice: 43}
    result = ProviderPass("tonapi", scans={"native": ProviderScan((raw,), False, "page_budget", 50)},
                          observations=items)
    watcher._annotate_sdk_linked_protocol_rows(result)
    progress = watcher._sdk_accounted_continuation(result, scope, ProviderProgress(100, 200))
    if conflict is None:
        assert native["durable_disposition"] == {"kind": "linked_jetton_notification",
            "notification_tx": notice, "committed_receiver_tx": receiver}
        assert progress.before_lt == 50 and progress.covered_until is None
        assert progress.last_completed_slot is None
        assert "accounted_readback" not in native
        assert watcher._sdk_window_accounting_diagnostic(
            provider="tonapi", capability="native", account=owner,
            matched=(notice,), unresolved=(sender,), observations=items,
        ) == {"accounted": (notice,), "unresolved": (sender,), "coverage_proven": False}
        native["durable_disposition"]["notification_tx"] = sender
        assert watcher._sdk_accounted_continuation(result, scope, ProviderProgress(100, 200)) is None
    else:
        assert "durable_disposition" not in native
        assert progress is None


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["tonapi", "toncenter"])
@pytest.mark.parametrize("conflict", [False, True])
async def test_resolve_native_reference_from_exact_sdk_response(provider, conflict):
    from copy import deepcopy
    from decimal import Decimal
    from app.domain.ton_provider_schedule import ProviderPassBudget
    from app.integrations.ton_sdk_evidence import native_observation
    from app.integrations.ton_sdk_provider_pass import ProviderPass, resolve_settlement_references
    from app.services.watcher_service import _sdk_verified_incoming
    source, wallet = ("0:" + x*64 for x in "ab")
    h = "11"*32
    message = {"hash": "22"*32, "source": source, "destination": wallet,
               "value": 123, "bounced": False}
    row = {"hash": h, "lt": 50, "account": wallet, "in_msg": message}
    if provider == "tonapi":
        row.update(utime=100, success=True, aborted=False)
        message.update(msg_type="int_msg", op_code="0x0", decoded_op_name="text_comment",
                       decoded_body={"text": "EFHC"})
    else:
        row.update(now=100, description={"aborted": False}, finality="finalized", mc_block_seqno=10)
        message.update(opcode="0x0", message_content={"decoded": {"type": "text_comment", "comment": "EFHC"}})
    item = {"observation": native_observation(provider, row, expected_account=wallet),
            "block_membership": True, "path_finality": {h: 10},
            "native_payload_class": "text_comment_candidate", "memo": "EFHC"}
    exact = deepcopy(row)
    if conflict:
        exact["in_msg"]["value"] = 124
    reader = SimpleNamespace(exact_transaction=AsyncMock(return_value=exact if provider == "tonapi"
                                                       else {"transactions": [exact]}))
    result = ProviderPass(provider, observations=[item])
    refs = await resolve_settlement_references(reader, result, wallet=wallet, masters={},
                                                budget=ProviderPassBudget.start())
    reader.exact_transaction.assert_awaited_once_with(h)
    if conflict:
        assert not refs and item["reference_resolution"] == "ValueError"
    else:
        assert len(refs) == 1 and refs[0].amount == Decimal("0.000000123")
        assert _sdk_verified_incoming(item, legacy_reference=refs[0]).tx_hash == h
        assert item["reference_resolution"] == "resolved"


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["tonapi", "toncenter"])
@pytest.mark.parametrize("conflict", [False, True])
async def test_resolve_jetton_receiver_from_exact_sdk_transactions(provider, conflict):
    import base64
    from copy import deepcopy
    from decimal import Decimal
    from app.domain.ton_provider_schedule import ProviderPassBudget
    from app.integrations.ton_sdk_evidence import jetton_observation
    from app.integrations.ton_sdk_provider_pass import ProviderPass, resolve_settlement_references
    from app.services.watcher_service import _sdk_verified_incoming
    source, wallet, master, sw, rw = ("0:" + x*64 for x in "abcde")
    sender, receiver, internal = (x*64 for x in "123")
    # Ordinary TEP-74 internal transfer, 100 atomic units, query 7, zero forward TON, text MEMO.
    raw = bytes.fromhex("b5ee9c7201010101003a00006f178d45190000000000000007164801555555555555555555555555555555555555555555555555555555555555555400000000011519210e")
    message = {"hash": internal, "source": sw, "destination": rw, "bounced": False}
    if provider == "tonapi":
        message["raw_body"] = raw.hex()
        success = {"success": True, "aborted": False, "compute_phase": {"success": True, "skipped": False},
                   "action_phase": {"success": True}, "utime": 100}
        row = {"transaction_hash": receiver, "jetton": {"address": master}, "utime": 100, "lt": 50}
    else:
        message["message_content"] = {"body": base64.b64encode(raw).decode()}
        success = {"description": {"aborted": False, "compute_ph": {"success": True, "skipped": False},
                                   "action": {"success": True}}, "now": 100, "finality": "finalized", "mc_block_seqno": 10}
        row = {"transaction_hash": sender, "jetton_master": master, "transaction_now": 100, "transaction_lt": 50}
    row.update(source=source, destination=wallet, amount="100")
    obs = jetton_observation(provider, row)
    path = {"source_transaction": obs.source_hash, "sender_tx": sender, "receiver_tx": receiver,
            "notification_tx": None, "internal_message": internal, "sender_wallet": sw, "recipient_wallet": rw,
            "internal_transfer": message, "internal_body_agreement": True}
    item = {"observation": obs, "asset": "EFHC", "block_membership": True, "transfer_direction": "incoming",
            "jetton_path": path, "path_finality": {sender: 10, receiver: 10},
            "jetton_payload": {"atomic": 100, "sender": source, "query_id": 7, "forward_ton_atomic": 0,
                               "payload_kind": "text", "memo": "EFHC"}}
    incoming = deepcopy(message)
    if conflict:
        incoming["source"] = rw
    txs = {receiver: {**success, "hash": receiver, "account": rw, "in_msg": incoming},
           sender: {**success, "hash": sender, "account": sw, "out_msgs": [deepcopy(message)]}}
    async def exact(identity):
        return txs[identity] if provider == "tonapi" else {"transactions": [txs[identity]]}
    async def lookup(owner, requested_master):
        assert requested_master == master
        address = {wallet: rw, source: sw}[owner]
        return ({"jetton": {"address": master}, "wallet_address": address} if provider == "tonapi" else
                {"jetton_wallets": [{"owner": owner, "jetton": master, "address": address}]})
    reader = SimpleNamespace(exact_transaction=AsyncMock(side_effect=exact), jetton_wallet=AsyncMock(side_effect=lookup))
    refs = await resolve_settlement_references(reader, ProviderPass(provider, observations=[item]), wallet=wallet,
                                                masters={"EFHC": master}, budget=ProviderPassBudget.start())
    assert reader.exact_transaction.await_count == 2
    if conflict:
        assert not refs and item["reference_resolution"] == "ValueError"
    else:
        assert len(refs) == 1 and refs[0].amount_asset == Decimal(100)
        assert _sdk_verified_incoming(item, legacy_reference=refs[0]).tx_hash == receiver


@pytest.mark.asyncio
async def test_sdk_resolves_only_exact_historical_binary_key(monkeypatch):
    import base64
    from decimal import Decimal
    from app.contracts.ton_watcher_contract import IncomingTx, TonAPIEvent
    from app.services import watcher_service as watcher
    h = "ab"*32
    encoded = base64.b64encode(bytes.fromhex(h)).decode()
    source, wallet = ("0:"+x*64 for x in "ab")
    reference = TonAPIEvent(h, source, wallet, Decimal(1), "memo", 100)
    tx = IncomingTx(h, source, wallet, Decimal(1), "memo", 100)
    monkeypatch.setattr(watcher, "_sdk_verified_incoming", lambda *a, **k: tx)
    monkeypatch.setattr(watcher.crud, "lock_sdk_watcher_transaction", AsyncMock())
    rows = Mock()
    read = AsyncMock(return_value=rows)
    monkeypatch.setattr(watcher.crud, "read_historical_ton_hashes", read)
    writer = AsyncMock(return_value="already_final")
    monkeypatch.setattr(watcher, "process_incoming_tx", writer)
    db = Mock()
    rows.fetchall.return_value = [("claim", encoded), ("inbox", encoded)]
    assert await watcher._process_sdk_qualification_tx(db, {}, legacy_reference=reference) == "already_final"
    assert writer.await_args.args[1].tx_hash == encoded
    writer.reset_mock()
    rows.fetchall.return_value = [("claim", h), ("inbox", encoded)]
    with pytest.raises(watcher.SDKSettlementIdentityConflict):
        await watcher._process_sdk_qualification_tx(db, {}, legacy_reference=reference)
    writer.assert_not_awaited()


@pytest.mark.parametrize("provider", ["tonapi", "toncenter"])
@pytest.mark.parametrize("conflict", [None, "missing", "output", "hash", "membership"])
def test_empty_external_command_durable_cursor(provider, conflict):
    from copy import deepcopy
    from app.integrations.ton_sdk_provider_pass import ProviderPass
    from app.integrations.ton_sdk_pagination import ProviderScan
    from app.services import watcher_service as watcher

    scope = ProviderScope("mainnet", provider, "0:" + "a" * 64, "native")
    identity = "11" * 32
    row = {"hash": identity, "account": scope.wallet, "lt": 50,
           "utime" if provider == "tonapi" else "now": 150,
           "in_msg": {"hash": "22" * 32, "msg_type": "ext_in_msg",
                      "source": None, "destination": scope.wallet, "value": 0, "bounced": False},
           "out_msgs": []}
    exact = deepcopy(row)
    item = {"capability": "native", "raw": row, "block_membership": True,
            "nondeposit_class": "external_zero_value_command", "masterchain_seqno": 42,
            "outgoing_messages": []}
    if conflict == "missing":
        exact.pop("out_msgs")
    elif conflict == "output":
        exact["out_msgs"] = [{"msg_type": "int_msg", "source": scope.wallet,
                              "destination": "0:" + "b" * 64, "hash": "33" * 32,
                              "created_lt": 51, "value": 1, "bounced": False}]
    elif conflict == "hash":
        exact["hash"] = "44" * 32
    elif conflict == "membership":
        item["block_membership"] = False
    item["exact_external_command"] = exact if provider == "tonapi" else {"transactions": [exact]}
    result = ProviderPass(provider, scans={"native": ProviderScan((row,), False, "page_budget", 50)},
                          observations=[item])
    watcher._annotate_sdk_empty_external_commands(result, wallet=scope.wallet)
    transition = watcher._sdk_accounted_continuation(result, scope, ProviderProgress(100, 200))
    if conflict is None:
        assert item["durable_disposition"] == {"kind": "external_zero_value_no_outputs",
                                               "tx_hash": identity, "masterchain_seqno": 42}
        assert transition.before_lt == 50
        assert transition.covered_until is None and transition.last_completed_slot is None
        payload = result.diagnostic_payload(slot=1800, network="mainnet", wallet=scope.wallet)
        assert payload["observations"][0]["exact_external_command"] == item["exact_external_command"]
        args = dict(provider=provider, capability="native", account=scope.wallet,
                    matched=(identity,), unresolved=("55" * 32,), observations=[item])
        assert watcher._sdk_window_accounting_diagnostic(**args) == {
            "accounted": (identity,), "unresolved": ("55" * 32,), "coverage_proven": False}
        item["durable_disposition"]["tx_hash"] = "66" * 32
        assert watcher._sdk_window_accounting_diagnostic(**args) == {
            "accounted": (), "unresolved": (identity, "55" * 32), "coverage_proven": False}
        assert watcher._sdk_accounted_continuation(result, scope, ProviderProgress(100, 200)) is None
    else:
        assert "durable_disposition" not in item and transition is None


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["tonapi", "toncenter"])
async def test_isolated_window_completion_requires_three_anchored_account_chains(monkeypatch, provider):
    from app.domain.ton_provider_schedule import ProviderPassBudget
    from app.integrations import ton_sdk_provider_pass as passes
    from app.integrations.ton_sdk_pagination import ProviderScan
    from app.services import watcher_service as watcher

    wallet, em, um, ew, uw = ("0:" + x * 64 for x in "abcde")
    scopes = {cap: ProviderScope("mainnet", provider, wallet, cap) for cap in ("native", "jetton")}
    progress = {cap: ProviderProgress(100, 200) for cap in scopes}
    slot = 1800 if provider == "tonapi" else 2700
    head = {"global_id": -239, "shard": "8000000000000000", "seqno": 100,
            ("workchain_id" if provider == "tonapi" else "workchain"): -1}
    def wallet_page(master, address):
        if provider == "tonapi":
            return {"jetton": {"address": master}, "wallet_address": address}
        return {"jetton_wallets": [{"owner": wallet, "jetton": master, "address": address}]}
    accounts = {"native": wallet, "EFHC": ew, "USDT": uw}
    anchors = {asset: {"network": "mainnet", "provider": provider, "account": account,
                       "anchor_hash": str(i) * 64, "anchor_lt": 10, "snapshot_utime": 220}
               for i, (asset, account) in enumerate(accounts.items(), 1)}
    result = passes.ProviderPass(provider, scans={cap: ProviderScan((), True, "end_of_history") for cap in scopes},
        masterchain=head if provider == "tonapi" else {"last": head},
        wallets={"EFHC": wallet_page(em, ew), "USDT": wallet_page(um, uw)})
    async def chain(reader, **args):
        row = {"hash": args["anchor_hash"], "lt": 10, "account": args["account"],
               ("utime" if provider == "tonapi" else "now"): 99}
        return (row,), {row["hash"]: 90}
    fetch = AsyncMock(side_effect=chain)
    monkeypatch.setattr(passes, "fetch_account_chain_window", fetch)
    await passes.collect_isolated_window_evidence(Mock(), result, network="mainnet", wallet=wallet,
        masters={"EFHC": em, "USDT": um}, progress=progress, anchors=anchors,
        budget=ProviderPassBudget.start(), max_transactions=10)
    assert fetch.await_count == 3
    assert set(result.isolated_windows) == set(accounts)
    monkeypatch.setattr(watcher, "get_settings", lambda: SimpleNamespace(ENV="ci"))
    cas = AsyncMock(return_value=True)
    monkeypatch.setattr(maintenance, "stage_isolated_provider_completion", cas)
    db = AsyncMock()
    usdt = result.isolated_windows.pop("USDT")
    assert not await watcher._stage_isolated_window_completion(db, result, scopes, progress, slot=slot)
    cas.assert_not_awaited()
    result.isolated_windows["USDT"] = usdt
    usdt["unresolved"] = ("44" * 32,)
    assert not await watcher._stage_isolated_window_completion(db, result, scopes, progress, slot=slot)
    cas.assert_not_awaited()
    usdt["unresolved"] = ()
    assert await watcher._stage_isolated_window_completion(db, result, scopes, progress, slot=slot)
    assert cas.await_count == 2
    for call in cas.await_args_list:
        scope = call.args[1]
        assert call.kwargs["expected"] == progress[scope.capability].encode(scope)
        assert call.kwargs["progress"] == ProviderProgress(200, 300, covered_until=200,
            last_completed_slot=slot, revision=1)
    db.commit.assert_not_awaited()
    assert result.diagnostic_payload(slot=slot, network="mainnet", wallet=wallet)["coverage_proven"] is False
    monkeypatch.setattr(watcher, "get_settings", lambda: SimpleNamespace(ENV="prod"))
    with pytest.raises(RuntimeError, match="requires CI"):
        await watcher._stage_isolated_window_completion(db, result, scopes, progress, slot=slot)


def test_tonapi_pinned_last_transaction_reads_the_selected_shard_account():
    from app.integrations.ton_account_state import tonapi_pinned_last_transaction

    def bits(value, width):
        return f"{value & ((1 << width) - 1):0{width}b}"

    def boc(cells, roots):
        payload = bytearray()
        for data, refs, exotic in cells:
            length = len(data)
            if length % 8:
                data += "1" + "0" * (7 - length % 8)
            payload.extend([len(refs) + (8 if exotic else 0), length // 8 + (length + 7) // 8])
            if data:
                payload.extend(int(data, 2).to_bytes(len(data) // 8, "big"))
            payload.extend(refs)
        header = bytes.fromhex("b5ee9c72") + bytes([1, 2, len(cells), len(roots), 0])
        return (header + len(payload).to_bytes(2, "big") + bytes(roots) + payload).hex()

    key, last_hash = int("ab" * 32, 16), int("33" * 32, 16)
    root_hash, state_hash = int("11" * 32, 16), int("22" * 32, 16)

    def block(workchain, seqno):
        return {"workchain": workchain, "shard": "8000000000000000", "seqno": seqno,
                "root_hash": f"{root_hash:064x}"}

    def proof(workchain, seqno, timestamp, *, pruned=False):
        state = (bits(0x9023AFE2, 32) + bits(-239, 32) + "0" * 8 + bits(workchain, 32)
                 + "0" * 64 + bits(seqno, 32) + "0" * 32 + bits(timestamp, 32) + "0" * 98)
        leaf = "10" + bits(256, 9) + bits(key, 256) + "0" * 10 + bits(last_hash, 256) + bits(12, 64)
        return boc([
            (bits(3, 8) + bits(root_hash, 256) + "0" * 16, [1], True),
            (bits(0x11EF55AA, 32) + bits(-239, 32), [2, 2, 3, 2], False),
            ("", [], False),
            (bits(4, 8) + "0" * 256 + bits(state_hash, 256) + "0" * 32, [4, 4], True),
            ("", [], False),
            (bits(3, 8) + bits(state_hash, 256) + "0" * 16, [6], True),
            (state, [7, 8, 7], False),
            ("", [], False),
            ("1", [9], False),
            (leaf, [10], pruned),
            ("", [], False),
        ], [0, 5])

    account = f"0:{key:064x}"
    wire = {"id": block(-1, 100), "shardblk": block(0, 101),
            "shard_proof": proof(-1, 100, 220), "proof": proof(0, 101, 215),
            "state": boc([("1100" + "0" * 8 + bits(key, 256), [], False)], [0])}
    scope = {"account": account, "network": "mainnet", "snapshot_utime": 220}
    assert tonapi_pinned_last_transaction(wire, **scope) == (f"{last_hash:064x}", 12)
    assert tonapi_pinned_last_transaction({**wire, "state": ""}, **{
        **scope, "account": "0:" + "ac" * 32,
    }) is None
    with pytest.raises(ValueError, match="pruned or exotic"):
        tonapi_pinned_last_transaction({**wire, "proof": proof(0, 101, 215, pruned=True)}, **scope)
    with pytest.raises(ValueError, match="snapshot scope"):
        tonapi_pinned_last_transaction(wire, **{**scope, "snapshot_utime": 219})


def test_historical_wallet_requires_owner_master_installed_code_and_state_init_address():
    from app.integrations.ton_account_state import historical_jetton_wallet_binding

    # Reference wallet layout with balance 17, standard addresses and embedded code 0xa5.
    data = ("te6ccgEBAgEASwABiREYAVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVAC"
            "7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u4AEAAqU=")
    state = {"state": "active", "code": "te6ccgEBAQEAAwAAAqU=", "data": data}
    scope = {"account": "0:413d04ef3c8ba5b0913eb88db066d71ed731f52e89c6e43ba4792190ef2849ff",
             "owner": "0:" + "a" * 64, "master": "0:" + "b" * 64,
             "network": "mainnet", "snapshot_utime": 220}
    assert historical_jetton_wallet_binding("toncenter", state, **scope)["owner"] == scope["owner"]
    for field in ("owner", "master"):
        with pytest.raises(ValueError, match="owner/master mismatch"):
            historical_jetton_wallet_binding("toncenter", state, **{**scope, field: "0:" + "c" * 64})
    with pytest.raises(ValueError, match="code mismatch"):
        historical_jetton_wallet_binding("toncenter", {**state, "code": "te6ccgEBAQEAAwAAAqY="}, **scope)
    with pytest.raises(ValueError, match="StateInit address mismatch"):
        historical_jetton_wallet_binding("toncenter", state, **{**scope, "account": "0:" + "d" * 64})
    assert historical_jetton_wallet_binding("toncenter", {"state": "nonexist"}, **scope) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["tonapi", "toncenter"])
async def test_collect_pinned_account_state_candidates(provider, monkeypatch):
    from app.domain.ton_provider_schedule import ProviderPassBudget
    from app.integrations import ton_account_state
    from app.integrations import ton_sdk_provider_pass as passes
    from app.integrations.ton_sdk_provider_pass import ProviderPass, collect_account_state_candidates
    from app.integrations.ton_sdk_pagination import ProviderScan
    wallet, em, um, ew, uw = ("0:" + x * 64 for x in "abcde")
    ref = {"workchain": -1, "shard": "8000000000000000", "seqno": 100,
           "root_hash": "11" * 32, "file_hash": "22" * 32}
    head = {**ref, "global_id": -239, "workchain_id": -1, "gen_utime": 220}
    def page(master, address):
        if provider == "tonapi":
            return {"jetton": {"address": master}, "wallet_address": address}
        return {"jetton_wallets": [{"owner": wallet, "jetton": master, "address": address}]}
    result = ProviderPass(provider, masterchain=head if provider == "tonapi" else {"last": head},
                          wallets={"EFHC": page(em, ew), "USDT": page(um, uw)},
                          scans={cap: ProviderScan((), True, "end_of_history") for cap in ("native", "jetton")})
    progress = {cap: ProviderProgress(100, 200) for cap in result.scans}
    scope_args = dict(network="mainnet", wallet=wallet, masters={"EFHC": em, "USDT": um}, progress=progress)
    by_hash = {h * 32: account for h, account in zip(("33", "44", "55"), (wallet, ew, uw))}
    by_account = {account: h for h, account in by_hash.items()}
    async def state(account, *, seqno):
        assert seqno == 100
        return {"block_id": ref, "last_transaction_id": {"lt": "10", "hash": by_account[account]}}
    async def exact(identity):
        return {"transactions": [{"hash": identity, "lt": 10, "now": 99, "account": by_hash[identity],
            "finality": "finalized", "mc_block_seqno": 90,
            "block_ref": {"workchain": 0, "shard": "8000000000000000", "seqno": 55}}]}
    reader = SimpleNamespace(raw_account_state=AsyncMock(return_value={"id": ref, "shardblk": {"workchain": 0},
                              "proof": "proof", "shard_proof": "shard_proof", "state": "state"}),
        historical_account_state=AsyncMock(side_effect=state), exact_transaction=AsyncMock(side_effect=exact),
        masterchain_member_block=AsyncMock(return_value={"blocks": [{**ref, "workchain": 0,
            "seqno": 55, "global_id": -239}]}))
    args = dict(network="mainnet", wallet=wallet, masters={"EFHC": em, "USDT": um},
                budget=ProviderPassBudget.start())

    def binding(source, response, *, account, owner, master, network, snapshot_utime):
        assert source == provider and snapshot_utime == 220 and owner == wallet
        return {"account": account, "owner": owner, "master": master}

    monkeypatch.setattr(ton_account_state, "historical_jetton_wallet_binding", binding)
    if provider == "tonapi":
        await collect_account_state_candidates(reader, result, **args)
        assert set(result.account_state_candidates) == {"native", "EFHC", "USDT"}
        assert reader.raw_account_state.await_count == 3
        with pytest.raises(ValueError, match="state proof encoding"):
            passes.provider_attested_anchors(result, **scope_args)
        assert all(c.kwargs["target_block"] == f"(-1,8000000000000000,100,{'11'*32},{'22'*32})"
                   for c in reader.raw_account_state.await_args_list)
        def pinned_last(response, *, account, network, snapshot_utime):
            assert response["id"] == ref and network == "mainnet" and snapshot_utime == 220
            return by_account[account], 10

        monkeypatch.setattr(ton_account_state, "tonapi_pinned_last_transaction", pinned_last)
        anchors = passes.provider_attested_anchors(result, **scope_args)
        assert {asset: anchor["anchor_hash"] for asset, anchor in anchors.items()} == {
            "native": by_account[wallet], "EFHC": by_account[ew], "USDT": by_account[uw],
        }
        marker = result.account_state_candidates["EFHC"].pop("historical_wallet_binding")
        assert passes.provider_attested_anchors(result, **scope_args) == {}
        result.account_state_candidates["EFHC"]["historical_wallet_binding"] = marker
        async def chain(reader, **kw):
            row = {"hash": kw["anchor_hash"], "lt": 10, "account": kw["account"], "utime": 99}
            return (row,), {row["hash"]: 90}

        fetch = AsyncMock(side_effect=chain)
        monkeypatch.setattr(passes, "fetch_account_chain_window", fetch)
        await passes.collect_provider_attested_windows(reader, result, **scope_args,
            budget=ProviderPassBudget.start(), max_transactions=10)
        assert fetch.await_count == 3
        assert set(result.provider_attested_windows) == set(anchors)
        reader.historical_account_state.assert_not_awaited()
        reader.raw_account_state.return_value = {**reader.raw_account_state.return_value,
            "id": {**ref, "root_hash": "44" * 32}}
        with pytest.raises(ValueError):
            await collect_account_state_candidates(reader, result, **args)
    else:
        await collect_account_state_candidates(reader, result, **args)
        assert set(result.account_state_candidates) == {"native", "EFHC", "USDT"}
        assert reader.exact_transaction.await_count == 3
        assert reader.masterchain_member_block.await_count == 3
        anchors = passes.provider_attested_anchors(result, **scope_args)
        assert set(anchors) == {"native", "EFHC", "USDT"}
        assert all(a["snapshot_utime"] == 220 and a["anchor_lt"] == 10 for a in anchors.values())
        async def chain(reader, **kw):
            row = {"hash": kw["anchor_hash"], "lt": 10, "account": kw["account"], "now": 99}
            return (row,), {row["hash"]: 90}
        fetch = AsyncMock(side_effect=chain)
        monkeypatch.setattr(passes, "fetch_account_chain_window", fetch)
        await passes.collect_provider_attested_windows(reader, result, **scope_args,
            budget=ProviderPassBudget.start(), max_transactions=10)
        assert fetch.await_count == 3
        assert set(result.provider_attested_windows) == set(anchors)
        assert not result.isolated_windows and not result.progress_transitions
        assert all("provider_attested_anchor" in row and "anchor_fixture" not in row
                   for row in result.provider_attested_windows.values())
        marker = result.account_state_candidates["USDT"].pop("provider_attested_anchor")
        assert passes.provider_attested_anchors(result, **scope_args) == {}
        result.account_state_candidates["USDT"]["provider_attested_anchor"] = marker
        head["gen_utime"] = 200
        assert passes.provider_attested_anchors(result, **scope_args) == {}
        head["gen_utime"] = 220
        by_hash[by_account[ew]] = wallet
        result.account_state_candidates.clear()
        with pytest.raises(ValueError, match="last transaction conflict"):
            await collect_account_state_candidates(reader, result, **args)
        assert set(result.account_state_candidates) == {"native"}
    # Keep the verified wallet's state diagnostic when a different asset is
    # missing from the index. The complete-window gate must still fail closed.
    if provider == "tonapi":
        reader.raw_account_state.return_value["id"] = ref
    else:
        by_hash[by_account[ew]] = ew
    result.errors["wallet:USDT"] = "JettonWalletNotIndexed"
    result.account_state_candidates.clear()
    await collect_account_state_candidates(reader, result, **args)
    assert set(result.account_state_candidates) == {"native", "EFHC"}
    assert result.account_state_candidates["EFHC"]["historical_wallet_binding"]["master"] == em
    assert passes.provider_attested_anchors(result, **scope_args) == {}
    assert all(c["authenticated"] is False for c in result.account_state_candidates.values())
    assert result.diagnostic_payload(slot=1800, network="mainnet", wallet=wallet)["coverage_proven"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["tonapi", "toncenter"])
async def test_paid_outgoing_uses_receiver_identity_and_linked_native_command(monkeypatch, provider):
    from copy import deepcopy
    from decimal import Decimal
    from app.integrations.ton_sdk_evidence import external_command_outgoing_evidence
    from app.integrations.ton_sdk_provider_pass import ProviderPass, compare_jetton_account_window
    from app.integrations.ton_sdk_pagination import ProviderScan
    from app.services import watcher_service as watcher
    owner, recipient, master, sw, rw = ("0:" + x * 64 for x in "abcde")
    sender, receiver, msg, command, cmdmsg, previous, ext = (x * 64 for x in "1234567")
    time_key = "utime" if provider == "tonapi" else "now"
    op_key = "op_code" if provider == "tonapi" else "opcode"
    body = {"raw_body": "aa"} if provider == "tonapi" else {"message_content": {"body": "qg=="}}
    success = ({"success": True, "aborted": False, "compute_phase": {"success": True, "skipped": False},
                "action_phase": {"success": True}} if provider == "tonapi" else
               {"description": {"aborted": False, "compute_ph": {"success": True, "skipped": False},
                                "action": {"success": True}}})
    internal = {**body, "hash": msg, "source": sw, "destination": rw, "bounced": False,
                op_key: "0x178d4519"}
    outbound = {**body, "hash": cmdmsg, "source": owner, "destination": sw, "bounced": False,
                "msg_type": "int_msg", "created_lt": 25, "value": 10, op_key: "0x0f8a7ea5"}
    raw = {"transaction_hash": receiver if provider == "tonapi" else sender,
           "source": owner, "destination": recipient, "amount": "100"}
    raw.update({"jetton": {"address": master}, "utime": 150, "lt": 30} if provider == "tonapi" else
               {"jetton_master": master, "transaction_now": 150, "transaction_lt": 30})
    path = {"source_transaction": raw["transaction_hash"], "sender_tx": sender, "receiver_tx": receiver,
            "notification_tx": None, "sender_wallet": sw, "recipient_wallet": rw,
            "internal_message": msg, "internal_transfer": internal}
    sender_tx = {**success, "hash": sender, "lt": 30, time_key: 150, "account": sw,
                 "in_msg": outbound, "out_msgs": [internal], "prev_trans_hash": previous, "prev_trans_lt": 10}
    prior = {**success, "hash": previous, "lt": 10, time_key: 99, "account": sw,
             "prev_trans_hash": "00" * 32, "prev_trans_lt": 0}
    payload = {"atomic": 100}
    item = {"capability": "jetton", "raw": raw, "asset": "EFHC", "block_membership": True,
            "transfer_direction": "outgoing", "path_finality": {sender: 90, receiver: 91},
            "jetton_path": path, "jetton_payload": payload, "outgoing_sender_tx": sender_tx}
    native = {"hash": command, "lt": 20, time_key: 149, "account": owner,
              "in_msg": {"hash": ext, "msg_type": "ext_in_msg", "source": None,
                         "destination": owner, "value": 0, "bounced": False}, "out_msgs": [outbound]}
    exact = deepcopy(native) if provider == "tonapi" else {"transactions": [deepcopy(native)]}
    nitem = {"capability": "native", "raw": native, "block_membership": True,
             "transfer_direction": "outgoing", "nondeposit_class": "external_zero_value_command",
             "masterchain_seqno": 89, "exact_external_command": exact,
             "outgoing_messages": list(external_command_outgoing_evidence(provider, native, exact, account=owner))}
    result = ProviderPass(provider, observations=[item, nitem])
    monkeypatch.setattr("app.integrations.ton_sdk_evidence.jetton_payload_evidence", lambda *a: payload)
    monkeypatch.setattr("app.integrations.ton_sdk_provider_pass.jetton_payload_evidence", lambda *a: payload)
    stored = {"id": 42, "tx_hash": receiver, "amount": Decimal("0.00000100"), "status": "PAID",
              "external_address": recipient, "hold_done": True, "refund_done": False, "processed_at": object()}
    rows = Mock(); rows.mappings.return_value.all.return_value = [stored]
    read = AsyncMock(return_value=rows)
    monkeypatch.setattr(watcher.crud, "read_sdk_withdrawal_evidence", read)
    db = Mock()
    await watcher._annotate_sdk_paid_outgoing(db, result, wallet=owner, master=master)
    assert receiver in read.await_args.args[1] and sender not in read.await_args.args[1]
    assert watcher._sdk_row_has_durable_disposition(item)
    watcher._annotate_sdk_linked_outgoing_commands(result, wallet=owner)
    assert watcher._sdk_native_disposition_identity(nitem) == command
    compared = compare_jetton_account_window(provider=provider, account=sw, owner=owner, master=master,
        anchor_hash=sender, anchor_lt=30, snapshot_utime=220, window_start=100, window_end=200,
        head_seqno=100, chain_rows=(sender_tx, prior), membership={sender: 90, previous: 80},
        scan=ProviderScan((raw,), True, "end_of_history"), observations=[item], resumed=False)
    assert compared == {"matched_receivers": (), "matched_senders": (sender,), "unresolved_chain": ()}
    assert watcher._sdk_window_accounting_diagnostic(provider=provider, capability="jetton", account=sw,
        matched=(sender,), unresolved=(), observations=[item]) == {
        "accounted": (sender,), "unresolved": (), "coverage_proven": False}
    for change in ({"status": "PENDING"}, {"tx_hash": sender}, {"refund_done": True},
                   {"amount": Decimal(2)}, {"external_address": owner}):
        item.pop("durable_disposition", None)
        nitem.pop("durable_disposition", None)
        rows.mappings.return_value.all.return_value = [{**stored, **change}]
        await watcher._annotate_sdk_paid_outgoing(db, result, wallet=owner, master=master)
        watcher._annotate_sdk_linked_outgoing_commands(result, wallet=owner)
        assert not watcher._sdk_row_has_durable_disposition(item)
        assert not watcher._sdk_row_has_durable_disposition(nitem)
    db.commit.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("provider,header,value", [
    ("tonapi", "Authorization", "Bearer synthetic-key"),
    ("toncenter", "X-API-Key", "synthetic-key"),
])
async def test_pinned_sdk_external_session_has_exact_credential(
    provider, header, value,
):
    from app.integrations.ton_sdk_transport import (
        open_tonapi_reader, open_toncenter_reader, _trace_config,
    )
    from types import SimpleNamespace
    opener = (
        open_tonapi_reader if provider == "tonapi"
        else open_toncenter_reader
    )
    # Actual pinned SDK external session; no HTTP request is made.
    async with opener(network="mainnet", api_key="synthetic-key") as reader:
        headers = reader._client._session.headers
        assert headers[header] == value
        assert not headers.get(
            "X-API-Key" if provider == "tonapi" else "Authorization"
        )
    trace = _trace_config(credential_header=(header, value))
    await trace.on_request_start[0](
        None, None, SimpleNamespace(headers={header: value})
    )
    with pytest.raises(RuntimeError, match="credential not attached"):
        await trace.on_request_start[0](
            None, None, SimpleNamespace(headers={})
        )


@pytest.mark.asyncio
async def test_failed_runtime_provider_slot_probes_only_after_real_failure(
    monkeypatch,
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.services.scheduler_service import SchedulerService
    from app.services.admin import admin_ton_credentials_service as health
    scheduler = SchedulerService()
    scheduler._ton_runtime = True
    scheduler._ton_candidate_jobs["tonapi"] = AsyncMock(side_effect=[
        None, SimpleNamespace(errors={}, progress_transitions={}),
        SimpleNamespace(errors={"masterchain": "TimeoutError"},
                        progress_transitions={}),
    ])
    check = AsyncMock()
    monkeypatch.setattr(health, "check_failed_provider_slot", check)
    await scheduler._run_ton_candidate_slot("tonapi", 1800)
    await scheduler._run_ton_candidate_slot("tonapi", 3600)
    check.assert_not_awaited()
    await scheduler._run_ton_candidate_slot("tonapi", 5400)
    check.assert_awaited_once_with("tonapi", 5400)


def test_shared_ton_admission_pacing_never_overtakes_physical_fifo():
    from app.core.ton_request_admission import GateState, decide

    first = decide(GateState(), now=10000, interval=2000, interactive=False)
    assert first.wait_ms == 0 and first.state.next_ms == 12000
    for interactive in (True, False):
        blocked = decide(first.state, now=11000, interval=2000, interactive=interactive)
        assert blocked.wait_ms == 1000 and blocked.state == first.state
    due = decide(first.state, now=12000, interval=2000, interactive=True)
    assert due.wait_ms == 0 and due.state.next_ms == 14000


def test_ton_admission_cooldown_does_not_grant_or_extend_the_gate():
    from app.core.ton_request_admission import GateState, decide, cooldown_ms
    state = GateState(next_ms=1000, cooldown_until_ms=40000)
    for interactive in (True, False):
        result = decide(state, now=2000, interval=2500, interactive=interactive)
        assert result.cooldown and result.wait_ms == 38000
        assert result.state == state
    assert cooldown_ms(None) == 30000
    assert cooldown_ms("120") == 120000
    assert cooldown_ms("invalid") == 30000
    assert cooldown_ms("9999999999999999999") == 86400000


@pytest.mark.asyncio
async def test_sdk_trace_gates_physical_start_and_observes_actual_429(monkeypatch):
    from app.integrations import ton_sdk_transport as transport
    from app.domain.ton_provider_schedule import ProviderPassBudget
    ticket = object()
    admit = AsyncMock(return_value=ticket)
    observe = AsyncMock()
    fence = AsyncMock()
    failure = AsyncMock()
    monkeypatch.setattr(transport, "admit_provider_request", admit)
    monkeypatch.setattr(transport, "assert_http_ticket_current", fence)
    monkeypatch.setattr(transport, "record_provider_response", observe)
    monkeypatch.setattr(transport, "record_provider_failure", failure)
    budget = ProviderPassBudget.start()
    gate = transport._trace_config(
        budget, ("Authorization", "Bearer fixture"),
        provider="tonapi", interactive=True,
    )
    context = SimpleNamespace()
    params = SimpleNamespace(headers={"Authorization": "Bearer fixture"})
    for hook in gate.on_request_start:
        await hook(None, context, params)
    admit.assert_awaited_once_with(
        "tonapi", interactive=True, authenticated=True, budget=budget,
    )
    for hook in gate.on_request_headers_sent:
        await hook(None, context, params)
    fence.assert_awaited_once_with(ticket)
    # A hidden persistent-connection resend cannot reuse the permit.
    with pytest.raises(RuntimeError, match="already used"):
        for hook in gate.on_request_headers_sent:
            await hook(None, context, params)
    for hook in gate.on_request_end:
        await hook(None, context, SimpleNamespace(response=SimpleNamespace(
            status=429, headers={"Retry-After": "42"},
        )))
    observe.assert_awaited_once_with("tonapi", 429, "42", ticket=ticket)
    failure.assert_not_awaited()


@pytest.mark.asyncio
async def test_ton_admission_never_admits_after_pass_budget(monkeypatch):
    from app.core import ton_request_admission as gate
    from app.domain.ton_provider_schedule import ProviderPassBudget, RequestAdmissionClosed
    attempt = AsyncMock(return_value=gate.Decision(gate.GateState(), 2500))
    monkeypatch.setattr(gate, "_attempt", attempt)
    monkeypatch.setattr(gate, "_enqueue", AsyncMock())
    cancel = AsyncMock()
    monkeypatch.setattr(gate, "_cancel_pending", cancel)
    budget = ProviderPassBudget(0, lambda: 779)
    with pytest.raises(RequestAdmissionClosed):
        await gate.admit_provider_request("tonapi", budget=budget)
    attempt.assert_awaited_once()
    cancel.assert_awaited_once()


@pytest.mark.parametrize("configured,page,pages", [
    (1000, 1000, 10), (10000, 1000, 10), (200, 200, 50), (50, 50, 100),
])
@pytest.mark.asyncio
async def test_scheduled_history_default_batch_and_existing_bounds(
    monkeypatch, configured, page, pages,
):
    from app.domain.ton_provider_schedule import ProviderPassBudget
    from app.services import watcher_service as watcher
    monkeypatch.setattr(watcher, "get_settings", lambda: SimpleNamespace(
        TON_MAIN_WALLET="0:" + "a" * 64, TON_WATCHER_POLL_LIMIT=configured,
        TON_RECONCILE_HOURS=24,
    ))
    run = AsyncMock()
    monkeypatch.setattr(watcher, "run_sdk_candidate_pass", run)
    budget = ProviderPassBudget.start()
    await watcher.run_scheduled_sdk_pass("toncenter", 86400, budget)
    assert run.await_args.kwargs["limit"] == page
    assert run.await_args.kwargs["max_pages"] == pages
    assert run.await_args.kwargs["budget"] is budget


@pytest.mark.parametrize("provider,auth,legacy,tonapi,center,expected", [
    ("tonapi", True, 2500, None, None, 2000),
    ("toncenter", True, 2500, None, None, 2000),
    ("tonapi", False, 2500, None, None, 5000),
    ("toncenter", False, 2500, None, None, 2000),
    ("tonapi", True, 3000, None, None, 3000),
    ("toncenter", True, 3000, None, None, 3000),
    ("tonapi", True, 3000, 1500, None, 2000),
    ("toncenter", True, 3000, None, 250, 2000),
    ("toncenter", False, 2500, None, 250, 2000),
    ("tonapi", True, 2500, 2501, None, 2501),
    ("toncenter", True, 2500, None, 3000, 3000),
    ("tonapi", False, 2500, 2000, None, 5000),
])
def test_provider_spacing_preserves_intentional_override(
    provider, auth, legacy, tonapi, center, expected,
):
    from app.core.ton_request_admission import provider_interval_ms
    config = SimpleNamespace(
        TON_PROVIDER_REQUEST_INTERVAL_MS=legacy,
        TON_API_REQUEST_INTERVAL_MS=tonapi,
        TONCENTER_REQUEST_INTERVAL_MS=center,
    )
    assert provider_interval_ms(
        provider, authenticated=auth, config=config,
    ) == expected


@pytest.mark.asyncio
async def test_trace_batch_partial_count_and_exact_membership():
    from app.integrations.ton_sdk_provider_pass import _TraceEvidenceReader

    hashes = [f"{i:064x}" for i in range(1, 24)]
    def trace(identity):
        return {"is_incomplete": False, "transactions": {
            identity: {"hash": identity},
        }}

    class Reader:
        def __init__(self):
            self.bulk = AsyncMock(return_value={"traces": [
                trace(identity) for identity in hashes[:-1]
            ]})
            self.single = AsyncMock(return_value={"traces": [
                trace(hashes[-1]),
            ]})

        async def traces_by_transactions(self, values):
            return await self.bulk(values)

        async def trace_by_transaction(self, identity):
            return await self.single(identity)

    async def admitted(call, *args):
        return await call(*args)

    reader = Reader()
    evidence = _TraceEvidenceReader(reader, admitted, "toncenter")
    evidence.add_candidates(hashes)
    for identity in hashes:
        page = await evidence.get(identity)
        assert identity in page["traces"][0]["transactions"]
    reader.bulk.assert_awaited_once_with(hashes)
    # Missing row has no batch proof; normal singleton verifies it.
    reader.single.assert_awaited_once_with(hashes[-1])


def test_trace_batch_duplicate_and_incomplete_never_supply_proof():
    from app.integrations.ton_sdk_provider_pass import _map_complete_traces
    identity = "11" * 32
    trace = {"is_incomplete": False, "transactions": {
        identity: {"hash": identity},
    }}
    with pytest.raises(ValueError, match="ambiguous"):
        _map_complete_traces({"traces": [trace, trace]}, {identity})
    with pytest.raises(ValueError, match="incomplete"):
        _map_complete_traces({"traces": [
            {**trace, "is_incomplete": True},
        ]}, {identity})
    assert _map_complete_traces({"traces": []}, {identity}) == {}


@pytest.mark.asyncio
async def test_toncenter_finality_reuses_block_but_verifies_every_hash():
    from app.integrations.ton_sdk_provider_pass import _finality_for_transaction
    ref = {"workchain": 0, "shard": "8000000000000000", "seqno": 55}
    rows = [{"hash": value * 64, "account": "0:" + "a" * 64,
             "lt": 101 + i, "now": 100, "block_ref": ref,
             "finality": "finalized", "mc_block_seqno": 90}
            for i, value in enumerate("123")]
    by_hash = {row["hash"]: row for row in rows}
    async def exact(identity):
        return {"transactions": [by_hash[identity]]}

    reader = SimpleNamespace(
        exact_transaction=AsyncMock(side_effect=exact),
        masterchain_member_block=AsyncMock(return_value={"blocks": [{
            **ref, "global_id": -239, "root_hash": "11" * 32,
            "file_hash": "22" * 32,
        }]}),
    )

    async def admitted(call, *args):
        return await call(*args)

    cache = {}
    for row in rows[:2]:
        assert await _finality_for_transaction(
            admitted, reader, "toncenter", "mainnet", 100,
            row, row["hash"], block_evidence=cache,
        ) == 90
    assert reader.exact_transaction.await_count == 2
    reader.masterchain_member_block.assert_awaited_once()
    with pytest.raises(ValueError, match="transaction conflict"):
        await _finality_for_transaction(
            admitted, reader, "toncenter", "mainnet", 100,
            {**rows[2], "lt": 999}, rows[2]["hash"],
            block_evidence=cache,
        )
    assert reader.exact_transaction.await_count == 3
    reader.masterchain_member_block.assert_awaited_once()


@pytest.mark.asyncio
async def test_full_block_batch_reduces_exact_reads_without_skipping_hashes():
    from app.integrations.ton_sdk_provider_pass import _finality_for_transaction
    ref = {"workchain": 0, "shard": "8000000000000000", "seqno": 55}
    rows = [{"hash": f"{i:064x}", "account": "0:" + "a" * 64,
             "lt": 100 + i, "now": 100, "block_ref": ref,
             "finality": "finalized", "mc_block_seqno": 90}
            for i in range(1, 24)]

    class Reader:
        def __init__(self):
            self.batch = AsyncMock(return_value={"transactions": rows})
            self.exact_transaction = AsyncMock(return_value={
                "transactions": [rows[-1]],
            })
            self.masterchain_member_block = AsyncMock(return_value={
                "blocks": [{**ref, "global_id": -239,
                            "root_hash": "11" * 32,
                            "file_hash": "22" * 32}],
            })

        async def transactions_in_account_block(self, account, block):
            return await self.batch(account, block)

    async def admitted(call, *args):
        return await call(*args)

    reader = Reader()
    cache = {}
    for row in rows:
        assert await _finality_for_transaction(
            admitted, reader, "toncenter", "mainnet", 100, row,
            row["hash"], block_evidence=cache,
        ) == 90
    reader.batch.assert_awaited_once_with(rows[0]["account"], ref)
    reader.exact_transaction.assert_not_awaited()
    reader.masterchain_member_block.assert_awaited_once()
    with pytest.raises(ValueError, match="transaction conflict"):
        await _finality_for_transaction(
            admitted, reader, "toncenter", "mainnet", 100,
            {**rows[-1], "now": 99}, rows[-1]["hash"],
            block_evidence=cache,
        )


@pytest.mark.asyncio
async def test_block_batch_saturation_and_missing_fall_back_to_exact():
    from app.integrations.ton_sdk_provider_pass import _center_exact_in_block
    ref = {"workchain": 0, "shard": "8000000000000000", "seqno": 55}
    row = {"hash": "11" * 32, "account": "0:" + "a" * 64,
           "lt": 12, "now": 100, "block_ref": ref,
           "finality": "finalized", "mc_block_seqno": 90}

    class Reader:
        def __init__(self, values):
            self.batch = AsyncMock(return_value={"transactions": values})
            self.exact_transaction = AsyncMock(return_value={
                "transactions": [row],
            })

        async def transactions_in_account_block(self, account, block):
            return await self.batch(account, block)

    async def admitted(call, *args):
        return await call(*args)

    for values in ([row] * 1000, [{**row, "hash": "22" * 32}], []):
        reader = Reader(values)
        result = await _center_exact_in_block(
            admitted, reader, row, row["hash"], "mainnet", {},
        )
        assert result == {"transactions": [row]}
        reader.exact_transaction.assert_awaited_once_with(row["hash"])


@pytest.mark.parametrize("status", [400, 404, 405, 422, 429, 503])
@pytest.mark.asyncio
async def test_trace_batch_unsupported_once_but_rate_and_server_fail_closed(status):
    from app.integrations.ton_sdk_provider_pass import _TraceEvidenceReader

    hashes = ["11" * 32, "22" * 32]
    failure = RuntimeError("provider status")
    failure.status = status

    class Reader:
        def __init__(self):
            self.bulk = AsyncMock(side_effect=failure)
            self.single = AsyncMock(side_effect=lambda identity: {
                "traces": [{"is_incomplete": False, "transactions": {
                    identity: {"hash": identity},
                }}],
            })

        async def traces_by_transactions(self, values):
            return await self.bulk(values)

        async def trace_by_transaction(self, identity):
            return await self.single(identity)

    async def admitted(call, *args):
        return await call(*args)

    reader = Reader()
    evidence = _TraceEvidenceReader(reader, admitted, "toncenter")
    evidence.add_candidates(hashes)
    if status in (429, 503):
        with pytest.raises(RuntimeError, match="provider status"):
            await evidence.get(hashes[0])
        reader.single.assert_not_awaited()
    else:
        for identity in hashes:
            assert identity in (await evidence.get(identity))["traces"][0]["transactions"]
        assert reader.single.await_count == 2
    reader.bulk.assert_awaited_once_with(hashes)


@pytest.mark.parametrize("status", [400, 404, 405, 422, 429, 503])
@pytest.mark.asyncio
async def test_block_batch_unsupported_once_but_rate_and_server_fail_closed(status):
    from app.integrations.ton_sdk_provider_pass import _center_exact_in_block
    ref = {"workchain": 0, "shard": "8000000000000000", "seqno": 55}
    rows = [{"hash": value * 64, "account": "0:" + "a" * 64,
             "lt": 12, "now": 100, "block_ref": ref,
             "finality": "finalized", "mc_block_seqno": 90}
            for value in "12"]
    by_hash = {row["hash"]: row for row in rows}
    failure = RuntimeError("provider status")
    failure.status = status

    class Reader:
        def __init__(self):
            self.batch = AsyncMock(side_effect=failure)
            self.exact_transaction = AsyncMock(side_effect=lambda identity: {
                "transactions": [by_hash[identity]],
            })

        async def transactions_in_account_block(self, account, block):
            return await self.batch(account, block)

    async def admitted(call, *args):
        return await call(*args)

    reader = Reader()
    cache = {}
    if status in (429, 503):
        with pytest.raises(RuntimeError, match="provider status"):
            await _center_exact_in_block(
                admitted, reader, rows[0], rows[0]["hash"], "mainnet", cache,
            )
        reader.exact_transaction.assert_not_awaited()
    else:
        for row in rows:
            assert await _center_exact_in_block(
                admitted, reader, row, row["hash"], "mainnet", cache,
            ) == {"transactions": [row]}
        assert reader.exact_transaction.await_count == 2
    reader.batch.assert_awaited_once_with(rows[0]["account"], ref)


@pytest.mark.asyncio
async def test_historical_zero_local_failure_records_fixed_reason(monkeypatch):
    from app.integrations import ton_sdk_provider_pass as candidate
    from app.integrations import ton_usdt_zero_window as zero
    from app.integrations.ton_sdk_pagination import ProviderScan
    from app.domain.ton_provider_schedule import ProviderPassBudget

    async def capped(*_args, **_kwargs):
        raise zero.HistoricalZeroEvidenceError(
            "window_block_budget", "historical shard window exceeds the block budget"
        )

    monkeypatch.setattr(zero, "tonapi_usdt_zero_window", capped)
    monkeypatch.setattr(candidate, "masterchain_head_seqno", lambda *_a, **_k: 100)
    result = candidate.ProviderPass(
        "tonapi", errors={"wallet:USDT": "TONAPINotFoundError"},
        scans={
            "native": ProviderScan((), True, "end_of_history"),
            "jetton": ProviderScan((), True, "end_of_history"),
        },
    )
    wallet = "0:" + "1" * 64
    progress = {cap: ProviderProgress(100, 200) for cap in result.scans}
    await candidate.collect_provider_attested_windows(
        object(), result, network="mainnet", wallet=wallet,
        masters={"EFHC": "0:" + "2" * 64, "USDT": "0:" + "3" * 64},
        progress=progress, budget=ProviderPassBudget.start(), max_transactions=100,
    )
    assert result.errors["historical_zero:USDT"] == "window_block_budget"
    assert result.zero_operation_windows == {}
    assert not result.complete_scan
