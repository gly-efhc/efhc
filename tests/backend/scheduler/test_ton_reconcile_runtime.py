"""Scheduler/Admin reconciliation boundary: synthetic upstream and session seams."""
from unittest.mock import AsyncMock

import pytest

from app.routes import admin_routes
from app.scheduler.check_ton_inbox import run_once as scheduled_ton_inbox
from app.schemas.admin.admin_core_api_schemas import TonReconcileIn
from app.services import ton_inbox_service as scheduler
from fastapi import HTTPException

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    "initial,full,expected,watermark",
    [
        ({"error_network": 1}, {"credited": 1}, "error", True),
        ({"credited": 1}, {"error_network": 1}, "error", False),
        ({}, {}, "ok", True),
    ],
)
async def test_tick_does_not_report_false_success(
    monkeypatch, initial, full, expected, watermark,
):
    assert scheduled_ton_inbox is scheduler.run_once
    db = AsyncMock()
    retry = AsyncMock(return_value={"credited": 1})
    success = AsyncMock()
    audit = AsyncMock()
    monkeypatch.setattr(scheduler.watcher, "process_incoming_payments", AsyncMock(return_value=initial))
    monkeypatch.setattr(scheduler.watcher, "reprocess_unfinished_logs", retry)
    monkeypatch.setattr(scheduler.watcher, "reconcile_last_hours", AsyncMock(return_value=full))
    monkeypatch.setattr(scheduler, "_record_reconcile_success", success)
    monkeypatch.setattr(scheduler, "_insert_scheduler_log", audit)
    monkeypatch.setattr(scheduler, "expire_shop_intents", AsyncMock(return_value=0))

    result = await scheduler.run_tick(db, do_reconcile=True)

    assert result.status == expected
    assert result.error_text == ("TON_UPSTREAM_UNAVAILABLE" if expected == "error" else None)
    assert success.await_count == int(watermark)
    retry.assert_awaited_once()
    assert audit.await_args.kwargs["status"] == expected
    assert audit.await_args.kwargs["error_text"] == result.error_text
    db.commit.assert_not_awaited()


@pytest.mark.parametrize("result", ["pending_manual", "credited", "not_found"])
async def test_admin_replay_owns_remaining_commit(monkeypatch, result):
    db = AsyncMock()
    monkeypatch.setattr(admin_routes, "reprocess_single_tx", AsyncMock(return_value=result))
    if result == "not_found":
        with pytest.raises(HTTPException) as exc:
            await admin_routes.admin_reprocess_efhc_deposit_tx("synthetic", db=db, _auth=None)
        assert exc.value.status_code == 404
        db.commit.assert_not_awaited()
    else:
        response = await admin_routes.admin_reprocess_efhc_deposit_tx("synthetic", db=db, _auth=None)
        assert response.replay_status == result
        db.commit.assert_awaited_once()


async def test_admin_reconcile_network_failure_is_not_success(monkeypatch):
    db = AsyncMock()
    monkeypatch.setattr(admin_routes, "reconcile_last_hours", AsyncMock(return_value={"error_network": 1}))
    monkeypatch.setattr(admin_routes, "summarize_reconcile_diagnostics", AsyncMock(return_value={}))
    result = await admin_routes.ton_reconcile(TonReconcileIn(), db=db, _auth=None)
    assert result.ok is False
    assert result.processed == 0
    assert result.errors == 1
    db.commit.assert_awaited_once()


@pytest.mark.parametrize("phase, outcome, error_code", [
    ("new", "error_retry", "TON_SETTLEMENT_RETRY_PENDING"),
    ("retry", "error_network_retry", "TON_UPSTREAM_UNAVAILABLE"),
    ("reconcile", "error_retry", "TON_SETTLEMENT_RETRY_PENDING"),
])
async def test_retryable_outcome_is_not_scheduler_success(monkeypatch, phase, outcome, error_code):
    db = AsyncMock()
    counters = {name: ({outcome: 1} if name == phase else {"credited": 1})
                for name in ("new", "retry", "reconcile")}
    for name, method in (("new", "process_incoming_payments"),
                         ("retry", "reprocess_unfinished_logs"),
                         ("reconcile", "reconcile_last_hours")):
        monkeypatch.setattr(scheduler.watcher, method, AsyncMock(return_value=counters[name]))
    watermark, audit = AsyncMock(), AsyncMock()
    monkeypatch.setattr(scheduler, "_record_reconcile_success", watermark)
    monkeypatch.setattr(scheduler, "_insert_scheduler_log", audit)
    monkeypatch.setattr(scheduler, "expire_shop_intents", AsyncMock(return_value=0))
    result = await scheduler.run_tick(db, do_reconcile=True)
    assert result.status == "error"
    assert result.error_text == error_code
    assert watermark.await_count == int(phase != "reconcile")
    assert audit.await_args.kwargs["status"] == "error"


@pytest.mark.parametrize("outcome,expected", [
    ("error_retry", "TON_SETTLEMENT_RETRY_PENDING"),
    ("error_network_retry", "TON_UPSTREAM_UNAVAILABLE"),
    ("credited", None),
])
async def test_activity_watermark_only_after_success(monkeypatch, outcome, expected):
    db = AsyncMock()
    monkeypatch.setattr(scheduler, "_activity_last_success", AsyncMock(return_value=None))
    incoming = AsyncMock(return_value={outcome: 1})
    retry = AsyncMock()
    monkeypatch.setattr(scheduler.watcher, "process_incoming_payments", incoming)
    monkeypatch.setattr(scheduler.watcher, "reprocess_unfinished_logs", retry)
    watermark, audit = AsyncMock(), AsyncMock()
    monkeypatch.setattr(scheduler, "_activity_record_success", watermark)
    monkeypatch.setattr(scheduler, "_insert_scheduler_log", audit)
    result = await scheduler._run_activity_check(db, provider="toncenter")
    assert result["status"] == ("error" if expected else "ok")
    assert result.get("error_code") == expected
    assert watermark.await_count == int(expected is None)
    assert incoming.await_args.kwargs["provider_only"] == "toncenter"
    retry.assert_not_awaited()
    db.commit.assert_awaited_once()


@pytest.mark.parametrize("started,ended,busy,expected_provider,expected_reason,skipped_slots", [
    (1801, 1802, None, "toncenter", None, []),
    (2699, 2705, None, "toncenter", None, [("toncenter", 2700)]),
    (2701, 2702, None, "tonapi", None, []),
    (3599, 3605, None, "tonapi", None, [("tonapi", 3600)]),
    (3601, 3602, None, "toncenter", None, []),
    (4499, 4501, None, "toncenter", None, [("toncenter", 4500)]),
    (4501, 4502, None, "tonapi", None, []),
    (2700, 2701, None, None, "scheduled_due", []),
    (2701, 2702, 0, None, "provider_busy", []),
    (2701, 2702, 1, None, "provider_busy", []),
])
async def test_submission_dispatch_and_crossed_slot(monkeypatch, started, ended, busy,
                                                    expected_provider, expected_reason, skipped_slots):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from unittest.mock import Mock
    db, lock_db = AsyncMock(), AsyncMock()
    wallet = "0:" + "a" * 64
    monkeypatch.setattr(scheduler, "get_settings",
                        lambda: SimpleNamespace(TON_MAIN_WALLET=wallet, TON_NETWORK="mainnet"))
    clock = Mock()
    clock.now.side_effect = [datetime.fromtimestamp(t, timezone.utc) for t in (started, ended)]
    monkeypatch.setattr(scheduler, "datetime", clock)
    guards = [Mock(), Mock()]
    for i, guard in enumerate(guards):
        guard.scalar_one.return_value = i != busy
    acquire = AsyncMock(side_effect=guards)
    claim = AsyncMock(return_value=True)
    scan = AsyncMock(return_value={"status": "ok", "stats": {"incoming_credited": 1}})
    monkeypatch.setattr(scheduler.maintenance, "try_ton_advisory_lock", acquire)
    monkeypatch.setattr(scheduler.maintenance, "claim_provider_dispatch", claim)
    monkeypatch.setattr(scheduler, "_run_activity_check", scan)
    result = await scheduler._run_deposit_submission(db, lock_db)
    if expected_reason:
        assert result["reason"] == expected_reason
        scan.assert_not_awaited()
        claim.assert_not_awaited()
        lock_db.commit.assert_not_awaited()
    else:
        scan.assert_awaited_once_with(db, provider=expected_provider)
        assert [(c.args[1].provider, c.args[2]) for c in claim.await_args_list] == skipped_slots
        assert all(c.args[0] is lock_db for c in claim.await_args_list)
        lock_db.commit.assert_awaited_once()
    assert acquire.await_count == (1 if busy == 0 else 2)


async def test_submission_cooldown_never_suppresses_planned_slot(monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from unittest.mock import Mock
    db, lock_db = AsyncMock(), AsyncMock()
    monkeypatch.setattr(scheduler, "get_settings", lambda: SimpleNamespace(
        TON_MAIN_WALLET="0:"+"a"*64, TON_NETWORK="mainnet"))
    clock = Mock()
    clock.now.return_value = datetime.fromtimestamp(2699, timezone.utc)
    monkeypatch.setattr(scheduler, "datetime", clock)
    guard = Mock()
    guard.scalar_one.return_value = True
    monkeypatch.setattr(scheduler.maintenance, "try_ton_advisory_lock", AsyncMock(return_value=guard))
    claim = AsyncMock()
    monkeypatch.setattr(scheduler.maintenance, "claim_provider_dispatch", claim)
    monkeypatch.setattr(scheduler, "_run_activity_check", AsyncMock(return_value={
        "status": "skipped", "reason": "cooldown", "stats": {}}))
    assert (await scheduler._run_deposit_submission(db, lock_db))["reason"] == "cooldown"
    claim.assert_not_awaited()
    lock_db.commit.assert_not_awaited()


@pytest.mark.parametrize("hours,stats,role,status", [
    (6, {"credited": 1}, "SuperAdmin", 200),
    (168, {"error_network": 1}, "SuperAdmin", 200),
    (6, {"credited": 1}, "Analyst", 403),
])
async def test_admin_reconcile_real_postgres_diagnostics(
    db_session, monkeypatch, hours, stats, role, status,
):
    import httpx
    from fastapi import FastAPI
    from app import deps

    app = FastAPI()
    app.include_router(admin_routes.router)

    async def isolated_db():
        yield db_session

    async def verified_principal():
        return deps.VerifiedAdminPrincipal(
            global_id=88,
            admin_id=1,
            role=role,
            is_admin=True,
            auth_source="isolated-postgresql-test",
        )

    app.dependency_overrides[deps.get_db] = isolated_db
    app.dependency_overrides[
        deps.require_admin_or_nft_or_key
    ] = verified_principal
    upstream = AsyncMock(return_value=stats)
    monkeypatch.setattr(admin_routes, "reconcile_last_hours", upstream)
    # Exercise both real PostgreSQL diagnostic queries, not a fake DB.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/admin/ton/reconcile", json={"last_hours": hours},
        )
    assert response.status_code == status
    if status == 403:
        upstream.assert_not_awaited()
        return
    upstream.assert_awaited_once()
    assert upstream.await_args.kwargs["hours"] == hours
    result = response.json()
    assert result["diagnostics"] == {}
    assert result["ok"] is ("error_network" not in stats)
    assert result["credited"] == stats.get("credited", 0)
    if "error_network" in stats:
        assert result["errors"] == 1
        assert result["note"] == (
            "Не удалось получить входящие операции от TON API."
        )
