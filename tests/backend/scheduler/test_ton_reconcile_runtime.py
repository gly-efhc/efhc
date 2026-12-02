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
