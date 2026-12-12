"""Isolated PostgreSQL progress, CAS and provider guard qualification."""
from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text

from app.scheduler.ton_provider_schedule import ProviderProgress, ProviderScope
from app.services import scheduler_maintenance_service as maintenance

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def scopes():
    wallet = "0:" + uuid.uuid4().hex * 2
    return (
        ProviderScope("mainnet", "tonapi", wallet, "native"),
        ProviderScope("mainnet", "toncenter", wallet, "native"),
    )


async def test_provider_locks_are_independent_and_survive_work_commit(integration_session_factory):
    factory = integration_session_factory
    a, b = scopes()
    async with factory() as lock_a, factory() as lock_b, factory() as work:
        assert (await maintenance.try_ton_advisory_lock(lock_a, *a.advisory_keys)).scalar_one()
        assert (await maintenance.try_ton_advisory_lock(lock_b, *b.advisory_keys)).scalar_one()
        assert not (await maintenance.try_ton_advisory_lock(work, *a.advisory_keys)).scalar_one()
        await work.commit()
        assert not (await maintenance.try_ton_advisory_lock(work, *a.advisory_keys)).scalar_one()
        await work.rollback()
        await lock_a.rollback()
        assert (await maintenance.try_ton_advisory_lock(work, *a.advisory_keys)).scalar_one()
        await work.rollback()


async def test_restart_cas_and_rollback(integration_session_factory):
    factory = integration_session_factory
    scope, other = scopes()
    first = ProviderProgress(100, 200)
    async def apply(expected, progress):
        async with factory() as db, db.begin():
            return await maintenance.stage_provider_continuation(
                db, scope, expected=expected, progress=progress)
    try:
        assert await apply(None, first)
        async with factory() as db:
            loaded, raw = await maintenance.read_provider_progress(db, scope)
            assert loaded == first
            assert await maintenance.read_provider_progress(db, other) == (None, None)
        # Two independent workers use exactly the same persisted revision.
        second = first.resume(scope, before_lt=42)
        alternate = first.resume(scope, before_lt=41)
        results = await asyncio.gather(apply(raw, second), apply(raw, alternate))
        assert sorted(results) == [False, True]
        winner = second if results[0] else alternate
        async with factory() as db:
            current, current_raw = await maintenance.read_provider_progress(db, scope)
            assert current == winner
            assert await maintenance.stage_provider_continuation(
                db, scope, expected=current_raw, progress=winner.resume(scope, before_lt=40))
            await db.rollback()
        async with factory() as db:
            assert (await maintenance.read_provider_progress(db, scope))[0] == winner
            assert await maintenance.read_provider_progress(db, other) == (None, None)
    finally:
        async with factory() as db, db.begin():
            await db.execute(text("DELETE FROM efhc_core.app_settings WHERE key = :key"),
                             {"key": scope.key})


async def test_initial_uncovered_window_survives_restart_without_advancing(integration_session_factory):
    factory = integration_session_factory
    scope, other = scopes()
    try:
        async with factory() as db, db.begin():
            progress = await maintenance.load_or_initialize_provider_progress(
                db, scope, window_start=100, window_end=200)
            assert progress == ProviderProgress(100, 200)
        async with factory() as db, db.begin():
            same = await maintenance.load_or_initialize_provider_progress(
                db, scope, window_start=300, window_end=400)
            assert same == progress
            assert await maintenance.read_provider_progress(db, other) == (None, None)
        async with factory() as db:
            await maintenance.load_or_initialize_provider_progress(
                db, other, window_start=100, window_end=200)
            await db.rollback()
        async with factory() as db:
            assert (await maintenance.read_provider_progress(db, scope))[0] == progress
            assert await maintenance.read_provider_progress(db, other) == (None, None)
    finally:
        async with factory() as db, db.begin():
            await db.execute(text("DELETE FROM efhc_core.app_settings WHERE key = :key"),
                             {"key": scope.key})

@pytest.mark.parametrize("atomic,expected", [(100000000, "31.00000000"), (1012345678, "40.12345678")])
async def test_sdk_watcher_concurrent_credit_rollback_and_accounted_cas(
        db_clean, integration_session_factory, monkeypatch, atomic, expected):
    """Actual existing Watcher/Bank/Ledger, synthetic SDK evidence, disposable PG."""
    import base64
    from datetime import UTC, datetime
    from decimal import Decimal
    from app.integrations.ton_api import TonAPIEvent
    from app.integrations.ton_sdk_evidence import jetton_observation
    from app.integrations.ton_sdk_pagination import ProviderScan
    from app.integrations.ton_sdk_provider_pass import ProviderPass
    from app.services import watcher_service as watcher

    factory = integration_session_factory
    scope, peer = scopes()
    scope = ProviderScope("mainnet", "tonapi", scope.wallet, "jetton")
    peer = ProviderScope("mainnet", "toncenter", scope.wallet, "jetton")
    from app.domain.finance.ton_assets import EFHC_JETTON_MASTER_ADDRESS
    from app.lib.ton_address import canonicalize_ton_address
    sender = "0:" + "b"*64
    master = canonicalize_ton_address(EFHC_JETTON_MASTER_ADDRESS)
    monkeypatch.setattr(watcher, "TON_MAIN_WALLET", scope.wallet)
    async with factory() as db:
        gid = (await db.execute(text("INSERT INTO efhc_core.users (main_balance, bonus_balance) VALUES (30, 7) RETURNING global_id"))).scalar_one()
        await db.commit()
    utime = int(datetime.now(UTC).timestamp()) - 2
    h = uuid.uuid4().hex * 2
    memo = f"EFHC:GID:{gid:010d}"
    legacy = TonAPIEvent(h, sender, scope.wallet, Decimal(0), memo, utime,
                         "JETTON", master, Decimal(atomic))
    sender_hash = uuid.uuid4().hex * 2
    path = {"sender_tx": sender_hash, "receiver_tx": h, "notification_tx": "33"*32,
            "internal_body_agreement": True, "notification_body_agreement": True}
    def candidate(provider):
        row = {"source": sender, "destination": scope.wallet, "amount": str(atomic)}
        if provider == "tonapi":
            row.update(transaction_hash=h, jetton={"address": master}, lt=50, utime=utime)
        else:
            row.update(transaction_hash=base64.b64encode(bytes.fromhex(sender_hash)).decode(),
                       jetton_master=master, transaction_lt=50, transaction_now=utime)
        exact_path = {**path, "source_transaction": h if provider == "tonapi" else sender_hash}
        return {"capability": "jetton", "raw": row, "observation": jetton_observation(provider, row),
                "asset": "EFHC", "jetton_path": exact_path,
                "jetton_payload": {"atomic": atomic, "sender": sender, "payload_kind": "text", "memo": memo},
                "block_membership": True, "path_finality": {v: 100 for v in
                    (path["sender_tx"], path["receiver_tx"], path["notification_tx"])}}
    a, b = candidate("tonapi"), candidate("toncenter")
    original = watcher._ton_log_upsert
    async def fail_final(*args, **kwargs):
        if kwargs.get("status") == watcher.STATUS_CREDITED:
            raise RuntimeError("synthetic final status failure")
        return await original(*args, **kwargs)
    monkeypatch.setattr(watcher, "_ton_log_upsert", fail_final)
    async with factory() as db:
        with pytest.raises(RuntimeError, match="synthetic final status"):
            await watcher._process_sdk_qualification_tx(db, a, legacy_reference=legacy)
        await db.rollback()
    monkeypatch.setattr(watcher, "_ton_log_upsert", original)
    async def state(db):
        result = await db.execute(text("""
            SELECT (SELECT main_balance FROM efhc_core.users WHERE global_id=:gid),
                   (SELECT count(*) FROM efhc_core.tx_hash_locks WHERE tx_hash=:h),
                   (SELECT count(*) FROM efhc_core.ton_inbox_logs WHERE tx_hash=:h),
                   (SELECT count(*) FROM efhc_core.efhc_transfers_log
                       WHERE idempotency_key IN (:key,:mirror))
        """), {"gid": gid, "h": h, "key": f"jetton:efhc:direct:{h}",
                "mirror": f"mirror:jetton:efhc:direct:{h}"})
        return tuple(result.one())
    async with factory() as db:
        assert await state(db) == (Decimal("30"), 0, 0, 0)
    async def apply(item):
        result = ProviderPass(item["observation"].provider, observations=[item])
        return await watcher.settle_sdk_verified_observations(
            result, references=(legacy,), session_factory=factory,
        )
    results = await asyncio.wait_for(asyncio.gather(apply(a), apply(b)), timeout=30)
    assert sorted(next(iter(result)) for result in results) == ["already_final", "credited"]
    from dataclasses import replace
    alternate = replace(legacy, tx_hash=base64.b64encode(bytes.fromhex(h)).decode())
    assert await watcher.settle_sdk_verified_observations(
        ProviderPass("toncenter", observations=[b]), references=(alternate,), session_factory=factory,
    ) == {"already_final": 1}
    missing = ProviderPass("tonapi", observations=[a])
    assert await watcher.settle_sdk_verified_observations(
        missing, references=(), session_factory=factory,
    ) == {"unresolved": 1}
    initial = ProviderProgress(utime-100, utime+100)
    async with factory() as db:
        assert await state(db) == (Decimal(expected), 1, 1, 2)
        await watcher._annotate_sdk_historical_identity(db, [a, b])
        await watcher._annotate_sdk_accounted_rows(db, [a, b])
        assert a["accounted_readback"] and b["accounted_readback"]
        await maintenance.load_or_initialize_provider_progress(db, scope, window_start=initial.window_start,
                                                               window_end=initial.window_end)
        await db.commit()
    result = ProviderPass("tonapi", scans={"jetton": ProviderScan((a["raw"],), False, "page_budget", 50)},
                          observations=[a])
    async with factory() as db:
        assert await watcher._stage_sdk_accounted_continuation(db, result, scope, initial)
        await db.rollback()
    async with factory() as db:
        assert (await maintenance.read_provider_progress(db, scope))[0] == initial
        assert await watcher._stage_sdk_accounted_continuation(db, result, scope, initial)
        await db.commit()
    async with factory() as db:
        current, _ = await maintenance.read_provider_progress(db, scope)
        assert current == initial.resume(scope, before_lt=50)
        assert current.covered_until is None and current.last_completed_slot is None
        assert await maintenance.read_provider_progress(db, peer) == (None, None)
        assert await state(db) == (Decimal(expected), 1, 1, 2)

async def test_center_accounted_lt_cas_restart_and_uncovered_replay(db_clean, integration_session_factory):
    from app.integrations.ton_sdk_pagination import ProviderScan, scan_toncenter
    from app.integrations.ton_sdk_provider_pass import ProviderPass
    from app.services import watcher_service as watcher
    from unittest.mock import AsyncMock

    factory = integration_session_factory
    peer, scope = scopes()
    initial = ProviderProgress(100, 200)
    a = {"lt": 50, "now": 150, "hash": "a"}
    b = {"lt": 40, "now": 140, "hash": "b"}
    late = {"lt": 60, "now": 160, "hash": "late"}
    async with factory() as db, db.begin():
        assert await maintenance.stage_provider_continuation(db, scope, expected=None, progress=initial)
    page = await scan_toncenter(AsyncMock(side_effect=[{"transactions": [a]}, {"transactions": [a]}]),
                                jetton=False, start_utime=100, end_utime=200, limit=1, max_pages=1)
    result = ProviderPass("toncenter", scans={"native": page},
                          observations=[{"capability": "native", "raw": a, "accounted_readback": False}])
    async with factory() as db, db.begin():
        await watcher._stage_sdk_qualification_progress(db, result, {"native": scope}, {"native": initial})
        assert result.progress_transitions == {}
        result.observations[0]["accounted_readback"] = True
        await watcher._stage_sdk_qualification_progress(db, result, {"native": scope}, {"native": initial})
        assert result.progress_transitions["native"] == {
            "from_revision": 0, "to_revision": 1, "before_lt": 50,
            "kind": "accounted_cursor", "coverage_proven": False,
        }
    async with factory() as db:
        current, _ = await maintenance.read_provider_progress(db, scope)
        assert current == initial.resume(scope, before_lt=50)
        assert await maintenance.read_provider_progress(db, peer) == (None, None)
    fetch = AsyncMock(side_effect=[{"transactions": [b]}, {"transactions": [b]}, {"transactions": []}])
    tail = await scan_toncenter(fetch, jetton=False, start_utime=100, end_utime=200,
                                limit=1, max_pages=2, resume_before_lt=current.before_lt)
    assert fetch.await_args_list[0].kwargs["end_lt"] == 49
    assert tail.exhausted and tail.records == (b,)
    result = ProviderPass("toncenter", scans={"native": tail},
                          observations=[{"capability": "native", "raw": b, "accounted_readback": True}])
    async with factory() as db:
        assert await watcher._stage_sdk_accounted_continuation(db, result, scope, current)
        await db.rollback()
    async with factory() as db, db.begin():
        assert (await maintenance.read_provider_progress(db, scope))[0] == current
        await watcher._stage_sdk_qualification_progress(db, result, {"native": scope}, {"native": current})
        assert result.progress_transitions["native"]["kind"] == "replay_uncovered"
    async with factory() as db:
        replay, _ = await maintenance.read_provider_progress(db, scope)
        assert replay == initial.__class__(100, 200, revision=2)
        assert replay.covered_until is None and replay.last_completed_slot is None
    head = AsyncMock(side_effect=[{"transactions": [late]}, {"transactions": [late]}])
    scan = await scan_toncenter(head, jetton=False, start_utime=100, end_utime=200,
                                limit=1, max_pages=1, resume_before_lt=replay.before_lt)
    assert "end_lt" not in head.await_args_list[0].kwargs
    assert scan.records == (late,)

    async with factory() as db:
        with pytest.raises(RuntimeError, match="CAS conflict"):
            await watcher._stage_sdk_qualification_progress(db, result, {"native": scope}, {"native": current})
        await db.rollback()
        assert (await maintenance.read_provider_progress(db, scope))[0] == replay


async def test_runtime_window_completion_two_scope_cas_rollback(integration_session_factory):
    factory = integration_session_factory
    native, _ = scopes()
    jetton = ProviderScope(native.network, native.provider, native.wallet, "jetton")
    first = ProviderProgress(100, 200)
    dispatch_key = f"{native.key}.dispatch"
    def completed(scope, progress):
        return progress.complete_window(scope, slot=1800, next_window_end=2000)
    try:
        async with factory() as db, db.begin():
            assert await maintenance.claim_provider_dispatch(db, native, 1800)
            for scope in (native, jetton):
                assert await maintenance.stage_provider_continuation(db, scope, expected=None, progress=first)
        async with factory() as db:
            assert not await maintenance.claim_provider_dispatch(db, native, 1800)
            assert await maintenance.stage_provider_window_completion(db, native,
                expected=first.encode(native), progress=completed(native, first), slot=1800)
            stale = ProviderProgress(100, 200, revision=1)
            assert not await maintenance.stage_provider_window_completion(db, jetton,
                expected=stale.encode(jetton), progress=completed(jetton, stale), slot=1800)
            await db.rollback()
        async with factory() as db, db.begin():
            for scope in (native, jetton):
                assert (await maintenance.read_provider_progress(db, scope))[0] == first
                assert await maintenance.stage_provider_window_completion(db, scope,
                    expected=first.encode(scope), progress=completed(scope, first), slot=1800)
        async with factory() as db:
            for scope in (native, jetton):
                assert (await maintenance.read_provider_progress(db, scope))[0] == completed(scope, first)
    finally:
        async with factory() as db, db.begin():
            for scope in (native, jetton):
                await db.execute(text("DELETE FROM efhc_core.app_settings WHERE key = :key"), {"key": scope.key})
            await db.execute(text("DELETE FROM efhc_core.app_settings WHERE key = :key"), {"key": dispatch_key})


async def test_submission_holds_both_provider_guards_and_persists_only_crossed_dispatch(
        integration_session_factory, monkeypatch):
    """Actual isolated PostgreSQL, synthetic scan; never call chain or ledger."""
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from unittest.mock import Mock, AsyncMock
    from app.services import ton_inbox_service as inbox

    factory = integration_session_factory
    a, b = scopes()
    monkeypatch.setattr(inbox, "get_settings", lambda: SimpleNamespace(
        TON_MAIN_WALLET=a.wallet, TON_NETWORK="mainnet"))
    clock = Mock()
    clock.now.side_effect = [datetime.fromtimestamp(x, timezone.utc) for x in (2699, 2705)]
    monkeypatch.setattr(inbox, "datetime", clock)

    async def scan(db, *, provider):
        assert provider == "toncenter"
        async with factory() as peer:
            for scope in (a, b):
                assert not (await maintenance.try_ton_advisory_lock(
                    peer, *scope.advisory_keys)).scalar_one()
            await peer.rollback()
        return {"status": "ok", "stats": {}}

    monkeypatch.setattr(inbox, "_run_activity_check", scan)
    try:
        async with factory() as work, factory() as guard:
            assert (await inbox._run_deposit_submission(work, guard))["status"] == "ok"
        # Independent session after the event: skip survives lock release.
        async with factory() as peer:
            for scope in (a, b):
                assert (await maintenance.try_ton_advisory_lock(
                    peer, *scope.advisory_keys)).scalar_one()
                assert await maintenance.read_provider_progress(peer, scope) == (None, None)
            assert not await maintenance.claim_provider_dispatch(peer, b, 2700)
            assert await maintenance.claim_provider_dispatch(peer, b, 4500)
            assert await maintenance.claim_provider_dispatch(peer, a, 3600)
            await peer.rollback()

        # A scheduled peer already holding either guard prevents the wake-up.
        attempt = AsyncMock()
        monkeypatch.setattr(inbox, "_run_activity_check", attempt)
        async with factory() as peer, factory() as work, factory() as guard:
            assert (await maintenance.try_ton_advisory_lock(peer, *b.advisory_keys)).scalar_one()
            assert (await inbox._run_deposit_submission(work, guard))["reason"] == "provider_busy"
            attempt.assert_not_awaited()
            await guard.rollback()
            await peer.rollback()
    finally:
        async with factory() as db, db.begin():
            await db.execute(text("DELETE FROM efhc_core.app_settings WHERE key IN (:a, :b)"),
                {"a": f"{a.key}.dispatch", "b": f"{b.key}.dispatch"})
